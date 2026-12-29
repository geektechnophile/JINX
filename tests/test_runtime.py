"""The platform pieces: the disk guard, the breaker, and what /healthz says about neighbours."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "services")]

from jinx_runtime import diskguard                                    # noqa: E402
from jinx_runtime.app import make_app                                 # noqa: E402
from jinx_runtime.breaker import Breaker                              # noqa: E402
from jinx_runtime.errors import Fault                                 # noqa: E402


# ---------- the disk guard ----------
def test_a_full_disk_is_a_sentence_and_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.setattr(diskguard, "free_mb", lambda path=".": 3)
    with pytest.raises(Fault, match="E_DISK"):
        diskguard.check(tmp_path)
    assert not list(tmp_path.iterdir())                  # the writer never started


def test_room_is_room(tmp_path, monkeypatch):
    monkeypatch.setattr(diskguard, "free_mb", lambda path=".": 40_000)
    diskguard.check(tmp_path)
    assert diskguard.enough(tmp_path)


def test_the_vault_refuses_to_write_on_a_full_disk(vault, monkeypatch):
    monkeypatch.setattr(diskguard, "free_mb", lambda path=".": 1)
    with pytest.raises(Fault, match="E_DISK"):
        with vault.tx():
            pass


# ---------- the breaker ----------
def test_five_failures_open_the_breaker_and_time_closes_it():
    clock = [0.0]
    breaker = Breaker(failures=5, window_seconds=60, open_seconds=300, what="the memory service",
                      clock=lambda: clock[0])
    for _ in range(4):
        breaker.record_failure()
    breaker.check()                                      # four is not enough
    breaker.record_failure()
    with pytest.raises(Fault, match="keeps failing"):
        breaker.check()
    clock[0] += 301
    breaker.check()                                      # five minutes later it tries again
    assert not breaker.is_open()


def test_a_success_clears_the_count_and_old_failures_expire():
    clock = [0.0]
    breaker = Breaker(failures=3, window_seconds=10, open_seconds=60, clock=lambda: clock[0])
    breaker.record_failure()
    breaker.record_failure()
    breaker.record_success()
    assert breaker.state()["failures"] == 0
    for _ in range(3):
        breaker.record_failure()
        clock[0] += 11                                   # each one older than the window
    assert not breaker.is_open()


# ---------- /healthz and its neighbours ----------
def test_healthz_reports_neighbours_without_going_unhealthy(monkeypatch):
    monkeypatch.setenv("HEALTH_DEPS", "http://127.0.0.1:9/healthz")
    from fastapi.testclient import TestClient               # needs the http client fastapi ships with

    app = make_app("brain", health=lambda: {"unlocked": True})
    body = TestClient(app).get("/healthz").json()
    assert body["ok"] is True and body["service"] == "brain" and body["unlocked"] is True
    assert body["deps"] == {"http://127.0.0.1:9/healthz": False}     # reported, not enforced


def test_healthz_says_nothing_about_neighbours_when_it_is_not_asked(monkeypatch):
    monkeypatch.delenv("HEALTH_DEPS", raising=False)
    from fastapi.testclient import TestClient

    body = TestClient(make_app("voice")).get("/healthz").json()
    assert "deps" not in body and body["ok"] is True
