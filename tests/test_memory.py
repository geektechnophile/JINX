"""The memory API, the Qdrant index and hybrid search, against a fake Qdrant and fake embeddings."""
import time

import httpx, pytest

from conftest import wait_for
from memory.search import content_words


def test_first_start_makes_a_key_a_recovery_code_and_a_token(locked_stack):
    r = locked_stack.http.post(f"{locked_stack.memory.url}/v1/memory/vault/unlock", json={"create": True})
    body = r.json()
    assert r.status_code == 200 and len(body["key"]) == 64 and body["recovery_code"].count("-") == 7
    assert body["token"] and locked_stack.http.get(f"{locked_stack.memory.url}/v1/memory/vault").json()["unlocked"]
    again = locked_stack.http.post(f"{locked_stack.memory.url}/v1/memory/vault/unlock", json={"create": True})
    assert again.status_code == 422 and "already exists" in again.json()["error"]["message"]


def test_the_recovery_code_opens_it_and_returns_the_key_again(locked_stack):
    created = locked_stack.http.post(f"{locked_stack.memory.url}/v1/memory/vault/unlock", json={"create": True}).json()
    r = locked_stack.http.post(f"{locked_stack.memory.url}/v1/memory/vault/lock",
                               headers={"Authorization": f"Bearer {created['token']}"})
    assert r.json() == {"unlocked": False}
    r = locked_stack.http.post(f"{locked_stack.memory.url}/v1/memory/vault/unlock",
                               json={"recovery_code": created["recovery_code"], "device_name": "phone"})
    assert r.json()["key"] == created["key"] and r.json()["token"] != created["token"]   # a new device gets its own
    bad = locked_stack.http.post(f"{locked_stack.memory.url}/v1/memory/vault/unlock", json={"key": "00" * 32})
    assert bad.status_code in (401, 422)                    # rejected either way, never opens


def test_ideas_principles_and_forgetting_through_the_api(stack):
    saved = stack.mem("POST", "ideas", {"text": "Build the invoice app with SQLite", "domain": "professional"})
    record_id = saved.json()["id"]
    assert stack.mem("GET", "ideas").json()[0]["transcript"].startswith("Build the invoice")
    assert stack.mem("PATCH", f"ideas/{record_id}", {"status": "active"}).status_code == 200
    assert stack.mem("GET", "ideas", ).json()[0]["status"] == "active"
    stack.settle()
    found = stack.mem("GET", "search?q=invoice app database").json()
    assert found["items"] and found["complete"] and found["items"][0]["id"] == record_id

    p = stack.mem("POST", "principles", {"statement": "Keep it simple."}).json()
    p2 = stack.mem("POST", "principles", {"id": p["id"], "statement": "Keep it simple, but tested."}).json()
    assert p2["version"] == 2 and stack.mem("GET", "principles").json()[0]["statement"].endswith("tested.")
    assert stack.mem("POST", "principles", {"id": p["id"], "retire": True}).status_code == 200
    assert stack.mem("GET", "principles").json() == []

    assert stack.mem("POST", "forget", {"kind": "idea", "id": record_id}).json() == {"forgotten": 1}
    assert stack.mem("GET", "ideas").json() == []
    stack.settle()
    assert stack.mem("GET", "search?q=invoice app database").json()["items"] == []
    assert all(p["payload"]["id"] != record_id for c in stack.qdrant.data.values() for p in c["points"].values())


def test_turn_returns_what_the_prompt_needs_and_saves_the_message_first(stack):
    stack.mem("POST", "ideas", {"text": "The invoice app should store everything in SQLite"})
    stack.settle()
    token = stack.http.headers["Authorization"].removeprefix("Bearer ")
    turn = stack.http.post(f"{stack.memory.url}/internal/v1/turn",
                           json={"token": token, "text": "Which database for the invoice app?", "device": "laptop",
                                 "budget": {"principles": 200, "memory": 850, "recent": 750}})
    body = turn.json()
    assert body["memory"] and body["memory"][0]["text"].startswith("The invoice app")
    assert body["message_id"] and body["session_id"] and body["complete"]
    reply = stack.http.post(f"{stack.memory.url}/internal/v1/messages",
                            json={"session_id": body["session_id"], "text": "SQLite.", "persona": "jinx"})
    assert reply.json()["id"]
    turn2 = stack.http.post(f"{stack.memory.url}/internal/v1/turn",
                            json={"token": token, "text": "Which database for the invoice app?", "device": "laptop",
                                  "session_id": body["session_id"],
                                  "budget": {"principles": 200, "memory": 850, "recent": 750}})
    recent = turn2.json()["recent"]
    assert [m["role"] for m in recent] == ["user", "assistant"]   # the turn just asked is never its own context
    assert all(m["id"] != turn2.json()["message_id"] for m in recent)


def test_search_falls_back_to_words_when_qdrant_is_down(stack):
    stack.mem("POST", "ideas", {"text": "The invoice app runs on SQLite"})
    stack.settle()
    stack.qdrant.down = True
    found = stack.mem("GET", "search?q=invoice sqlite").json()
    assert found["items"] and found["items"][0]["text"].startswith("The invoice app") and not found["complete"]
    stack.qdrant.down = False
    assert content_words("ok thanks") == [] and content_words("What about the invoice app?") == ["invoice", "app"]


def test_the_index_repairs_itself_after_someone_deletes_qdrant(stack):
    stack.mem("POST", "ideas", {"text": "Two shops want accounts and sharing"})
    stack.settle()
    collection = stack.qdrant.data["ideas"]
    collection["points"].clear()                             # as if Qdrant were rebuilt empty
    stack.memory_app.state.index.check_all()
    stack.memory_app.state.index.wake.set()
    wait_for(lambda: not stack.memory_app.state.index.dirty)
    assert collection["points"]


def test_backup_endpoint_makes_a_checked_file(stack):
    r = stack.mem("POST", "backup")
    assert r.json()["rows"]["thought_seeds"] >= 0 and r.json()["file"].endswith(".db")
    assert stack.mem("POST", "backup").json()["file"] == r.json()["file"]   # twice a day: the second replaces the first


def test_a_wrong_token_is_refused_everywhere(stack):
    good = stack.http.headers["Authorization"].removeprefix("Bearer ")
    stack.http.headers["Authorization"] = "Bearer made-up"
    for call in (lambda: stack.mem("GET", "ideas"), lambda: stack.mem("POST", "ideas", {"text": "x"}),
                 lambda: stack.mem("POST", "forget", {"kind": "idea", "id": "x"})):
        r = call()
        assert r.status_code == 401 and r.json()["error"]["code"] == "E_AUTH"
    assert stack.http.post(f"{stack.memory.url}/internal/v1/auth", json={"token": ""}).status_code == 401
    assert stack.http.post(f"{stack.memory.url}/internal/v1/auth", json={"token": good}).json()["tier"] == "laptop"


def test_new_idea_fields_are_checked_not_echoed(stack):
    for body in ({"text": ""}, {"text": "x", "domain": "wrong"}, {"text": "x", "extra": 1}, {}):
        r = stack.mem("POST", "ideas", body)
        assert r.status_code == 422 and r.json()["error"]["code"] == "E_VALIDATION"
        assert "extra" not in r.text or "extra" in r.json()["error"]["message"]   # names, never content
    assert stack.mem("PATCH", "ideas/no-such-id", {"transcript": "x"}).json()["error"]["code"] == "E_NOT_FOUND"


def test_goals_record_what_the_interview_asks(stack):
    g = stack.mem("POST", "goals", {"title": "Ship the invoice app", "domain": "professional",
                                    "area": "work", "cadence_days": 7, "target_date": "2027-01-31"})
    assert g.status_code == 201
    stack.mem("POST", "goals", {"title": "Run three times a week", "domain": "personal", "cadence_days": 7})
    goals = stack.mem("GET", "goals").json()
    assert [x["title"] for x in goals] == ["Ship the invoice app", "Run three times a week"]
    assert stack.mem("PATCH", f"goals/{g.json()['id']}", {"status": "done"}).status_code == 200
    assert stack.mem("GET", "goals").json()[0]["status"] == "done"
    assert stack.mem("POST", "goals", {"title": "", "domain": "personal"}).status_code == 422
    assert stack.mem("PATCH", "goals/nope", {"status": "done"}).json()["error"]["code"] == "E_NOT_FOUND"


def test_an_idea_touched_on_three_days_is_marked_circular(stack):
    stack.mem("POST", "ideas", {"text": "The invoice app should grow a marketplace"})
    stack.settle()
    with stack.memory_app.state.vault.tx() as db:
        idea = db.execute("SELECT id FROM thought_seeds").fetchone()["id"]
        device = db.execute("SELECT id FROM devices LIMIT 1").fetchone()["id"]
        for n, day in enumerate(("2026-12-01", "2026-12-03", "2026-12-05")):
            db.execute("INSERT INTO ops (op_id, device_id, hlc, entity, entity_id, fields, received_at) "
                       "VALUES (?,?,?,?,?,?,?)",
                       (f"op-{n}", device, f"000000000000{n}-0000-{device}", "thought_seeds", idea, "{}",
                        f"{day}T09:00:00.000Z"))
    turn = stack.http.post(f"{stack.memory.url}/internal/v1/turn",
                           json={"token": stack.http.headers["Authorization"].removeprefix("Bearer "),
                                 "text": "What about the marketplace for the invoice app?", "device": "laptop",
                                 "budget": {"principles": 200, "memory": 850, "recent": 750}}).json()
    assert turn["circular"] == [idea]


def test_verify_says_the_database_is_intact_and_the_index_is_the_one_it_expects(stack):
    """scripts/jinx verify asks this: integrity first, then whether Qdrant still matches the records."""
    stack.mem("POST", "ideas", {"text": "Build the invoice app with SQLite", "domain": "professional"})
    stack.settle()
    report = stack.http.post(f"{stack.memory.url}/internal/v1/verify",
                             json={"token": stack.http.headers["Authorization"].removeprefix("Bearer ")}).json()
    assert report["ok"] is True and report["problems"] == []
    assert report["rows"]["thought_seeds"] == 1
    assert report["index"]["model"] == "bge-small-en-v1.5"
    assert report["index"]["points"].get("ideas") == report["index"]["expected"].get("ideas")
    assert "sessions" in report["index"]["points"]


def test_the_same_text_is_never_embedded_twice():
    """A rebuild must cost the CPU what is new, not what the memory already holds."""
    from memory.index import CachedEmbedder

    calls = []

    def inner(texts):
        calls.append(list(texts))
        return [[float(len(t))] * 4 for t in texts]

    cache = CachedEmbedder(inner, limit=3)
    assert cache(["alpha", "beta", "alpha"]) == [[5.0] * 4, [4.0] * 4, [5.0] * 4]
    assert calls == [["alpha", "beta"]]                       # the repeat cost nothing
    cache(["gamma", "delta", "alpha"])
    assert calls[1] == ["gamma", "delta"]                     # alpha again from the cache
    assert len(cache) <= 3                                    # and the cache itself is bounded


def test_the_similar_check_falls_to_words_when_the_index_is_dead(stack):
    """C1: the contradiction detector still gets an answer, and the headers admit it is a weaker one."""
    stack.mem("POST", "ideas", {"text": "The invoice app must stay offline and store SQLite copies"})
    stack.settle()
    stack.qdrant.down = True
    url = f"{stack.memory.url}/internal/v1/similar"
    r = stack.http.post(url, json={"text": "offline invoice app", "entities": ["thought_seeds"]})
    assert r.status_code == 200 and r.headers["x-ladder"] == "words"
    assert r.headers["x-degraded"] == "meaning" and r.json()[0]["text"].startswith("The invoice app")
    stack.qdrant.down = False
    stack.memory_app.state.index.down_until = 0.0     # the 15 s cooldown after a dead server has passed
    r = stack.http.post(url, json={"text": "offline invoice app", "entities": ["thought_seeds"]})
    assert r.headers["x-ladder"] == "meaning" and "x-degraded" not in r.headers


def test_the_search_route_says_which_rung_answered(stack):
    stack.mem("POST", "ideas", {"text": "The invoice app runs on SQLite"})
    stack.settle()
    url = f"{stack.memory.url}/internal/v1/search"
    r = stack.http.post(url, json={"text": "invoice app"})
    assert r.headers["x-ladder"] == "meaning" and "x-degraded" not in r.headers and r.json()
    stack.qdrant.down = True
    r = stack.http.post(url, json={"text": "invoice app"})
    assert r.headers["x-ladder"] == "words" and r.headers["x-degraded"] == "meaning" and r.json()


def test_the_memory_runs_on_the_fake_embedder(tmp_path, qdrant, monkeypatch):
    """A4: `modules.embedder: fake` gives real search with no model file — the demo path."""
    import os
    from memory.api import create_app
    from jinx_runtime.config import config
    cfg = dict(config())
    cfg["modules"] = {**cfg.get("modules", {}), "embedder": "fake"}
    monkeypatch.setattr("memory.api.config", lambda: cfg)
    (tmp_path / "fake-sum").mkdir()
    app = create_app(data=str(tmp_path / "fake-sum"), qdrant_url=qdrant.url)     # no embed= passed
    from fakes import Server
    server = Server(app)
    try:
        http = httpx.Client(timeout=20, trust_env=False)
        first = http.post(f"{server.url}/v1/memory/vault/unlock", json={"create": True}).json()
        http.headers["Authorization"] = f"Bearer {first['token']}"
        http.post(f"{server.url}/v1/memory/ideas", json={"text": "The invoice app runs on SQLite"})
        http.post(f"{server.url}/v1/memory/ideas", json={"text": "A bakery needs morning light"})
        wait_for(lambda: app.state.index.checked_at and not app.state.index.dirty)
        found = http.get(f"{server.url}/v1/memory/search?q=invoice sqlite").json()
        assert found["items"] and found["items"][0]["text"].startswith("The invoice app")
        assert app.state.index.embed.model_name == "fake-embedder"
    finally:
        server.stop()


def test_the_vectors_are_quantized_and_the_scalars_stay_in_ram(stack):
    """B13: 4x less vector memory. The collection says so, and an older one is upgraded in place."""
    for name in ("ideas", "principles", "sessions"):
        config = stack.qdrant.data[name]["quantization_config"]
        assert config and config["scalar"]["type"] == "int8" and config["scalar"]["always_ram"] is True
    assert stack.qdrant.data["ideas"]["vectors"]["distance"] == "Cosine"

    stack.qdrant.data["ideas"]["quantization_config"] = None        # as if it were created before
    stack.memory_app.state.index._quantize("ideas")
    assert stack.qdrant.data["ideas"]["quantization_config"]["scalar"]["always_ram"] is True


def test_the_quantization_knob_is_in_the_config_and_can_be_turned_off(stack):
    from jinx_runtime.config import config
    assert str(config()["search"].get("quantize", "int8")) in ("int8", "off")
    from fakes import fake_embed
    from memory.index import Index
    quiet = Index(stack.memory_app.state.vault, fake_embed, "bge-small-en-v1.5", 384, stack.qdrant.url, "test-key",
                  quantize=False)
    assert quiet.quantize is False
    quiet._quantize("ideas")                       # a no-op, and it does not raise


def test_an_unknown_table_is_refused_not_crashed(stack):
    """`types` comes from the agent, which builds it from a model's answer. A table that does not
    exist used to be a KeyError and a 500; it is a 422 that names the tables that do."""
    r = stack.http.post(f"{stack.memory.url}/internal/v1/search", json={"text": "anything", "types": ["passwords"]})
    assert r.status_code == 422, r.text
    assert "passwords" in r.json()["error"]["message"]
    assert "thought_seeds" in r.json()["error"]["message"]


def test_the_tables_that_do_exist_are_searchable(stack):
    for table in ("thought_seeds", "messages", "principles"):
        r = stack.http.post(f"{stack.memory.url}/internal/v1/search", json={"text": "anything", "types": [table]})
        assert r.status_code == 200, (table, r.text)


def test_a_page_size_is_clamped_and_zero_is_refused(stack):
    url = f"{stack.memory.url}/internal/v1/search"
    assert stack.http.post(url, json={"text": "x", "limit": 0}).status_code == 422
    r = stack.http.post(url, json={"text": "x", "limit": 5000})
    assert r.status_code == 200 and len(r.json()) <= 50
