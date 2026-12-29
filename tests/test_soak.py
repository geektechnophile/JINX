"""C7: a long conversation must not grow the process.

The 24 h version is `scripts/soak.sh`, which runs this file with SOAK_TURNS high inside the image.
What runs here is the same measurement, short enough for every commit: talk for a few minutes,
then assert that the audio the UI has not played yet, the phrase cache, and the process's own RSS
all stay flat. VRAM is read from the model server's own report, so a leaking model list shows up
too. Nothing here needs a GPU: the numbers are measured, the model is the fake.
"""
import asyncio
import os
import time

import pytest

import avatar_router as ar

TURNS = int(os.environ.get("SOAK_TURNS", "60"))              # how many turns at most
SECONDS = float(os.environ.get("SOAK_SECONDS", "2"))        # or until this much time has passed
RSS_LIMIT_MB = float(os.environ.get("SOAK_RSS_LIMIT_MB", "24"))
WARMUP = max(1, min(TURNS, 5))                              # caches warm once, then must stay flat


def rss_mb():
    """This process's own resident memory, from the kernel, in MB."""
    with open("/proc/self/status", encoding="ascii") as f:
        for line in f:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    return 0.0


def say(router, n):
    """One spoken turn, all the way through the audio cache, without a UI to play it."""
    ws = ar.Session.__new__(ar.Session)          # the socket is not what is being measured

    class Quiet:
        sent = []

        async def send_text(self, text):
            self.sent.append(text)

    ws.ws, ws.sid, ws.seq, ws.cancelled = Quiet(), f"s{n}", 0, set()
    ws.history, ws.voice, ws.base, ws.voice_note = [], None, "", False
    return asyncio.run(router._emit(ws, f"r{n}",
                                    ar.said_already(f"Turn {n} says one thing. And then a second thing.")))


def test_a_long_conversation_keeps_flat_memory():
    router = ar.Router()
    router.speech = ar.SpeechCache(32)
    for n in range(WARMUP):                      # the caches warm here; everything after must be flat
        say(router, n)
    rss_before, bytes_before = rss_mb(), router.audio.bytes
    n, started = 0, time.monotonic()
    while n < TURNS and time.monotonic() - started < SECONDS:
        said = say(router, WARMUP + n)
        assert said and len(said) == 2
        n += 1
    growth = rss_mb() - rss_before
    assert len(router.audio) <= router.audio.limit and router.audio.bytes <= router.audio.max_bytes
    assert len(router.speech) <= 32
    assert router.audio.bytes <= bytes_before + n * 60_000         # bounded, not linear in text
    assert growth < RSS_LIMIT_MB, f"RSS grew {growth:.1f} MB over {n} turns after the warm-up"


def test_the_model_list_does_not_grow_turn_by_turn(stack):
    """The VRAM half: the same models answer every turn, so the resident set cannot creep."""
    sizes = []
    for n in range(5):
        assert stack.chat(f"turn {n}: what should I do about the invoice app?")[0] == 200
        report = stack.http.get(f"{stack.ollama.url}/api/ps").json()["models"]
        sizes.append(sorted((m["name"], m["size_vram"]) for m in report))
    assert len(sizes[-1]) == len(sizes[0]) and sizes[-1] == sizes[0]
    assert len(stack.ollama.loaded) <= 2         # day and the small role, nothing else


def test_the_soak_harness_is_reachable_from_the_scripts():
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "scripts/soak.sh"
    assert script.exists() and "SOAK_TURNS" in script.read_text(encoding="utf-8")
