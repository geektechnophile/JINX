"""The turn record: numbers the brain writes, bounded, and never in the way of an answer."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "services")]

from jinx_runtime import metrics                                           # noqa: E402
from conftest import wait_for                                        # noqa: E402


def test_a_turn_is_one_line_and_tail_reads_it_back(tmp_path):
    file = tmp_path / "metrics.jsonl"
    metrics.record("turn", {"lane": "fast", "prompt_tokens": 1200, "first_word_ms": 890}, file=file)
    metrics.record("turn", {"lane": "boardroom", "prompt_tokens": 4100}, file=file)

    lines = file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and all(json.loads(line)["kind"] == "turn" for line in lines)
    assert [e["lane"] for e in metrics.tail(5, file=file)] == ["fast", "boardroom"]
    assert metrics.tail(5, file=file)[0]["first_word_ms"] == 890


def test_the_record_holds_numbers_and_never_message_text(tmp_path):
    file = tmp_path / "metrics.jsonl"
    entry = metrics.record("turn", {"lane": "fast", "prompt_tokens": 10, "nested": {"x": 1}}, file=file)
    assert entry["lane"] == "fast" and entry["kind"] == "turn"
    assert "nested" not in entry                             # only flat numbers and short words
    assert metrics.tail(5, file=file)[0] == entry


def test_a_missing_or_unwritable_file_never_breaks_a_turn(tmp_path):
    entry = metrics.record("turn", {"a": 1}, file=Path("/proc/definitely/not/writable/x.jsonl"))
    assert entry["a"] == 1                                   # the answer still goes out
    assert metrics.tail(5, file=tmp_path / "nothing.jsonl") == []


def test_the_file_stays_small(tmp_path):
    file = tmp_path / "metrics.jsonl"
    for i in range(300):
        metrics.record("turn", {"n": i, "padding": "x" * 40}, file=file, max_bytes=4000)
    assert file.stat().st_size <= 4000
    kept = metrics.tail(1000, file=file)
    assert kept and kept[-1]["n"] == 299                     # the newest survive, the oldest go


def test_the_memory_service_writes_the_record_it_is_given(locked_stack):
    r = locked_stack.http.post(f"{locked_stack.memory.url}/internal/v1/metrics",
                               json={"kind": "turn", "lane": "fast", "prompt_tokens": 900})
    assert r.status_code == 200 and r.json()["kind"] == "turn"
    saved = (locked_stack.folder / "metrics.jsonl").read_text(encoding="utf-8").strip()
    assert json.loads(saved)["prompt_tokens"] == 900


def test_a_turn_leaves_a_record_behind(stack):
    """The brain must report its numbers without delaying the answer it just gave."""
    status, lines = stack.chat("hello")
    assert status == 200 and lines[-1]["type"] == "end"
    file = stack.folder / "metrics.jsonl"
    wait_for(lambda: any(e["kind"] == "turn" for e in metrics.tail(20, file=file)))
    turns = [e for e in metrics.tail(20, file=file) if e["kind"] == "turn"]
    assert turns[-1]["first_word_ms"] >= 0 and turns[-1]["prompt_tokens_estimated"] > 0
