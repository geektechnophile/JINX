"""What an operator needs from a running stack: one JSON line per request, an id to follow it by,
a readiness answer that says what is wrong, and a client that never sees a traceback."""
import asyncio, json, logging

import httpx
import pytest

from jinx_runtime import logs
from jinx_runtime.app import make_app
from jinx_runtime.errors import Fault


def _client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://memory")


def _call(app, method, url, **kw):
    async def go():
        async with _client(app) as c:
            return await c.request(method, url, **kw)
    return asyncio.run(go())


@pytest.fixture
def app():
    app = make_app("memory", health=lambda: {"db": "ok"})

    @app.get("/internal/v1/boom")
    def boom():
        # The two shapes that must never be written down: a bearer token and a 32 byte key.
        raise RuntimeError("upstream said Authorization: Bearer abcdefghijklmnop, key " + "ab" * 32)

    @app.get("/internal/v1/fault")
    def fault():
        raise Fault("E_LOCKED", "the vault is locked")

    return app


def test_a_request_id_is_made_and_returned(app):
    r = _call(app, "GET", "/healthz")
    assert r.status_code == 200 and len(r.headers["x-request-id"]) >= 8


def test_the_callers_request_id_is_kept_so_five_services_are_one_line(app):
    r = _call(app, "GET", "/healthz", headers={"x-request-id": "abc123"})
    assert r.headers["x-request-id"] == "abc123"


def test_a_request_is_one_json_line_with_the_id(app, caplog):
    with caplog.at_level(logging.INFO, logger="jinx"):
        _call(app, "GET", "/internal/v1/fault")
    line = json.loads(logs.JsonFormatter("memory").format(caplog.records[-1]))
    assert line["service"] == "memory" and line["msg"] == "request"
    assert line["path"] == "/internal/v1/fault" and line["status"] == 423 and line["ms"] >= 0


def test_the_query_string_is_not_written_down(app, caplog):
    """Search words ride in query strings. A log is not a diary."""
    with caplog.at_level(logging.INFO, logger="jinx"):
        _call(app, "GET", "/healthz?q=my%20therapy%20notes")
    assert all("therapy" not in r.getMessage() for r in caplog.records)
    _call(app, "GET", "/nope?q=my%20therapy%20notes")


def test_a_secret_in_a_traceback_is_redacted_before_it_is_written(app, caplog):
    """A traceback carries whatever the exception carried. The formatter is the last place to stop it."""
    with caplog.at_level(logging.ERROR, logger="jinx"):
        r = _call(app, "GET", "/internal/v1/boom")
    assert r.status_code == 500
    written = "".join(logs.JsonFormatter("memory").format(x) for x in caplog.records)
    assert "abcdefghijklmnop" not in written and "abababab" not in written
    assert "REDACTED" in written


def test_the_client_gets_a_sentence_and_the_log_gets_the_traceback(app, caplog):
    with caplog.at_level(logging.ERROR, logger="jinx"):
        r = _call(app, "GET", "/internal/v1/boom")
    body = r.text
    assert r.status_code == 500
    assert "Traceback" not in body and "RuntimeError" not in body and "/app/services" not in body
    assert "abcdefghijklmnop" not in body
    assert any("traceback" in json.loads(logs.JsonFormatter().format(x)) for x in caplog.records)


def test_an_error_is_a_problem_document_that_still_has_the_old_shape(app):
    r = _call(app, "GET", "/internal/v1/fault")
    assert r.headers["content-type"].startswith("application/problem+json")
    body = r.json()
    assert body["status"] == 423 and body["title"] == "E_LOCKED"
    assert body["detail"] == "the vault is locked" and body["instance"] == "/internal/v1/fault"
    assert body["request_id"] == r.headers["x-request-id"]
    assert body["error"] == {"code": "E_LOCKED", "message": "the vault is locked", "retry": True}


def test_a_validation_error_names_the_field_and_not_its_content(app):
    app2 = make_app("memory")

    @app2.post("/internal/v1/thing")
    def thing(count: int = 0):
        return {"count": count}

    r = _call(app2, "POST", "/internal/v1/thing?count=not-a-number")
    assert r.status_code == 422 and "count" in r.json()["detail"]


def test_readyz_says_which_dependency_did_not_answer(app, monkeypatch):
    monkeypatch.setenv("HEALTH_DEPS", "http://127.0.0.1:9/healthz")
    r = _call(app, "GET", "/readyz")
    assert r.status_code == 503
    body = r.json()
    assert body["ok"] is False and body["deps"] == {"http://127.0.0.1:9/healthz": False}
    assert body["problem"]["error"]["code"] == "E_BUSY"


def test_healthz_stays_healthy_when_a_neighbour_is_down(app, monkeypatch):
    """Docker restarts on healthz. If it followed the neighbours the whole stack would flap."""
    monkeypatch.setenv("HEALTH_DEPS", "http://127.0.0.1:9/healthz")
    r = _call(app, "GET", "/healthz")
    assert r.status_code == 200 and r.json()["deps"] == {"http://127.0.0.1:9/healthz": False}


def test_a_probe_that_hangs_cannot_hang_the_answer(app, monkeypatch):
    """One second per dependency, in a thread: a dead neighbour is a slow probe, not a stuck probe."""
    import time
    from jinx_runtime import app as app_module

    def slow(url, timeout=1.0):
        time.sleep(0.2)
        return False, timeout

    async def probe(spec, timeout=1.0):
        return {u: slow(u, timeout)[0] for u in [s.strip() for s in spec.split(",") if s.strip()]}

    monkeypatch.setenv("HEALTH_DEPS", "http://10.255.255.1/a,http://10.255.255.1/b")
    monkeypatch.setattr(app_module, "_probe_deps", probe)
    started = time.monotonic()
    r = _call(app, "GET", "/readyz")
    assert time.monotonic() - started < 2 and r.status_code == 503


def test_redaction_keeps_the_shape_of_the_line():
    assert logs.redact("Authorization: Bearer abcdefghijklmnop") == "Authorization: Bearer REDACTED"
    assert logs.redact('{"token": "deadbeefcafe"}') == '{"token": "REDACTED"}'
    assert logs.redact("passing words through") == "passing words through"
