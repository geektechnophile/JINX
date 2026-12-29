"""C6: a conversation that replays byte for byte, and a prompt budget that cannot creep.

The recorded answers in tests/fixtures/prompts.json are not a snapshot of a model: they are the
*prompts*. If a prompt changes on purpose, re-record with `python tests/test_replay.py --record`.
If it changes by accident, this test fails and says which lane grew.
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "services")]
os.environ.setdefault("JINX_CONFIG", str(ROOT / "config/jinx.yaml"))

import jinx_testkit as kit                                        # noqa: E402
from brain.router import build_prompt, route                      # noqa: E402
from jinx_runtime.config import config                            # noqa: E402

FIXTURE = Path(__file__).with_name("fixtures") / "prompts.json"
NOW = datetime(2026, 12, 29, 9, 30, tzinfo=timezone.utc)

CONTEXT = {"principles": [{"id": "p1", "kind": "principle", "at": "2026-12-01T10:00:00Z",
                           "text": "Keep it simple and show the month first"}],
           "memory": [{"id": "m1", "kind": "idea", "at": "2026-12-20T10:00:00Z",
                       "text": "The invoice app should show the month first"}],
           "recent": [{"id": "r1", "role": "user", "text": "hello"},
                      {"id": "r2", "role": "assistant", "text": "hi"}],
           "complete": True}
CRITIQUES = [("skeptic", {"point": "too much at once", "why": "one screen at a time", "severity": 3}),
             ("architect", {"point": "the month is the unit", "why": "it is how people think", "severity": 2}),
             ("lateral", {"point": "start from the last invoice", "why": "it already exists", "severity": 1})]


def prompts():
    """The two lanes that matter for prompt creep: a normal turn and a decision turn."""
    cfg = config()
    fast = build_prompt("what should I do about the invoice app?", route("laptop", None, cfg, text="",
                                                                        ), CONTEXT, now=NOW)
    boardroom = build_prompt("should I split the invoice app or keep it one screen?",
                             route("laptop", None, cfg, text="should I split it"), CONTEXT, now=NOW,
                             critiques=CRITIQUES)
    assert fast and boardroom
    return {"fast": (fast, None), "boardroom": (boardroom, None)}


def recorded():
    return kit.Replay.load(FIXTURE)


def test_a_replayed_prompt_gives_back_the_recorded_answer():
    replay = kit.Replay()
    messages = prompts()["fast"][0]
    key = replay.record(messages, "Answer recorded once.")
    assert replay.lookup(messages) == "Answer recorded once." and len(replay) == 1
    again = kit.Replay(json.loads(json.dumps(replay.answers)))
    assert again.lookup(messages) == "Answer recorded once." and key == kit.prompt_key(messages)


def test_a_changed_prompt_is_never_answered_from_the_old_recording():
    replay = kit.Replay()
    messages = prompts()["fast"][0]
    replay.record(messages, "Answer recorded once.")
    moved = [dict(m) for m in messages]
    moved[0]["content"] += "\nOne more rule."
    with pytest.raises(kit.MissingAnswer, match="re-record the fixture"):
        replay.lookup(moved)


def test_the_two_lanes_still_hash_to_the_recorded_prompts():
    """The prompt-creep gate: same config, same rules, same bytes."""
    fixture = recorded()
    if not fixture.answers:
        pytest.skip("no fixture yet: run python tests/test_replay.py --record")
    now = fixture.keys_for(prompts())
    assert now["fast"] != now["boardroom"]
    assert set(now.values()) == set(fixture.answers), (
        "a prompt changed: if it was on purpose, run python tests/test_replay.py --record")


def test_both_lanes_stay_inside_their_token_budget():
    limits = config()["observe"]["budget"]
    gate = kit.Budget({"fast": limits["fast_prompt_tokens"],
                       "boardroom": limits["boardroom_prompt_tokens"]})
    for lane, (messages, _) in prompts().items():
        found = gate.check(lane, messages)
        assert found["tokens"] <= found["limit"] and found["tokens"] > 0
    # and the shared rules alone must never quietly become most of a turn
    shared = prompts()["fast"][0][0]["content"]
    from jinx_runtime.util import tokens
    assert tokens(shared) < limits["fast_prompt_tokens"] / 2


if __name__ == "__main__":                                  # python tests/test_replay.py --record
    import sys
    if "--record" in sys.argv:
        lanes = kit.Replay().keys_for(prompts())            # {lane: prompt hash}
        replay = kit.Replay({key: lane for lane, key in lanes.items()})
        print(f"recorded {len(replay)} prompts into {replay.save(FIXTURE)}")
