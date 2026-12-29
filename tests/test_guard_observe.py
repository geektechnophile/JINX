"""D4 and D5: the host guard and the recorder, as libraries with no product attached."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "services")]

import jinx_guard                                                              # noqa: E402
import jinx_observe                                                            # noqa: E402

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)


def beat(**over):
    base = {"at": NOW.isoformat().replace("+00:00", "Z"), "on_ac": True, "gpu_temp_c": 60,
            "gpu_used_mb": 200}
    return {**base, **over}


def test_work_waits_for_a_machine_that_is_free_and_cool():
    assert jinx_guard.safe_to_work(beat(), now=NOW) is True
    assert jinx_guard.why_not(beat(), now=NOW) == ""
    cases = {
        "never reported": (None, "has never reported"),
        "no time": ({"on_ac": True}, "no readable time"),
        "stale": (beat(at=(NOW - timedelta(minutes=5)).isoformat()), "is 300 s old"),
        "battery": (beat(on_ac=False), "on battery"),
        "hot": (beat(gpu_temp_c=84), "84°C"),
        "hot and cooling": (beat(gpu_temp_c=76, _cooling=True), "already cooling"),
        "gpu in use": (beat(gpu_used_mb=2000), "2000 MB"),
    }
    for name, (heartbeat, said) in cases.items():
        assert jinx_guard.safe_to_work(heartbeat, now=NOW) is False, name
        assert said in jinx_guard.why_not(heartbeat, now=NOW), name


def test_the_limits_can_be_given_another_laptop(tmp_path):
    warm = beat(gpu_temp_c=70)
    assert jinx_guard.safe_to_work(warm, now=NOW) is True
    assert jinx_guard.safe_to_work(warm, now=NOW, limits={"pause_gpu_temp_c": 65}) is False
    assert jinx_guard.safe_to_work(beat(on_ac=False), now=NOW, limits={"require_ac": False}) is True


def metrics_file(tmp_path, events):
    path = tmp_path / "metrics.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in events) + "not json\n", encoding="utf-8")
    return path


def test_the_recorder_report_is_numbers_a_person_can_read(tmp_path):
    events = [{"ts": 1, "kind": "turn", "first_word_ms": 800, "search_ms": 20,
               "prompt_tokens_estimated": 2100, "memory_complete": True},
              {"ts": 2, "kind": "turn", "first_word_ms": 1800, "search_ms": 40,
               "prompt_tokens_estimated": 2600, "memory_complete": False},
              {"ts": 3, "kind": "turn", "first_word_ms": 1200, "search_ms": 30,
               "prompt_tokens_estimated": 2300, "memory_complete": True},
              {"ts": 4, "kind": "model", "model": "qwen3.5-text:9b"},
              {"ts": 5, "kind": "model", "model": "qwen3.5-text:9b"}]
    report = jinx_observe.summary(jinx_observe.read(metrics_file(tmp_path, events)))
    assert report["turns"] == 3 and report["slow_turns"] == 1
    assert report["first_word_ms"] == {"p50": 1200, "p95": 1800, "worst": 1800}
    assert report["prompt_tokens"] == {"p50": 2300, "largest": 2600}
    assert report["models"] == {"qwen3.5-text:9b": 2} and report["memory_incomplete"] == 1
    printed = jinx_observe.lines(report)
    assert any("p50 1200 ms" in line for line in printed)
    assert any("searched by words only" in line for line in printed)


def test_a_missing_or_empty_file_is_a_report_not_a_crash(tmp_path):
    assert jinx_observe.read(tmp_path / "nope.jsonl") == []
    assert jinx_observe.lines(jinx_observe.summary([])) == ["No turns have been recorded yet."]


def test_the_recorder_and_the_reader_use_the_same_shape(tmp_path):
    """D5's whole point: the write half and the read half cannot drift apart."""
    from jinx_runtime import metrics
    file = tmp_path / "live.jsonl"
    metrics.record("turn", {"first_word_ms": 900, "search_ms": 12, "prompt_tokens_estimated": 2000,
                            "memory_complete": True}, file=str(file))
    report = jinx_observe.summary(jinx_observe.read(file))
    assert report["turns"] == 1 and report["first_word_ms"]["p50"] == 900


def test_the_doctor_uses_the_packaged_observer():
    """D5: one reader, so the doctor and the tests cannot disagree about what a turn looked like."""
    doctor = (ROOT / "scripts/doctor.sh").read_text(encoding="utf-8")
    assert "python -m jinx_observe" in doctor or "python3 -m jinx_observe" in doctor
    assert "data/metrics.jsonl" in doctor
