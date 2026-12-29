"""The fake providers: one per port, so the whole stack runs with no weights and no GPU.

A port in `modules:` may be bound to `fake`. The provider behind it has the same shape as the real
one — same method names, same return types — so the code above it does not know the difference.
These are the same objects the suite uses; nothing here is a second implementation of the product.
"""
from __future__ import annotations

import hashlib
import json
import math

import numpy as np


class FakeLLM:
    """The `fake` llm provider: streams canned words with the same shape as Ollama."""

    name = "fake"

    def __init__(self, answers=None):
        self.answers = list(answers or [])
        self.calls, self.loaded_models = [], []

    async def chat(self, body, on_text=None):
        self.calls.append(body)
        answer = self.answers.pop(0) if self.answers else self._for(body)
        pieces = answer.split(" ")
        for n, piece in enumerate(pieces):
            if on_text:
                on_text(piece if n == len(pieces) - 1 else piece + " ")
        return answer, {"done": True, "done_reason": "stop", "eval_count": len(pieces),
                        "prompt_eval_count": 0, "eval_duration": 1_000_000}

    def _for(self, body):
        """A structured call needs structured words, or the contracts would fail for the wrong reason."""
        if isinstance(body.get("format"), dict):
            return json.dumps({"point": "offline", "why": "no weights were loaded", "severity": 1})
        return ("This is the offline model: the stack is running, and no weights were loaded. "
                "Say `modules.llm: ollama` in config/jinx.yaml to talk to the real one.")

    async def loaded(self):
        return self.loaded_models

    async def unload_all(self, limit=30):
        self.loaded_models = []


class FakeEmbedder:
    """The `fake` embedder: a stable vector from the words themselves, so search still ranks."""

    def __init__(self, dim=384):
        self.dim, self.model_name = int(dim), "fake-embedder"

    def __call__(self, texts):
        return [self._one(text) for text in texts]

    def _one(self, text):
        vector = [0.0] * self.dim
        for word in (text or "").lower().split():
            digest = hashlib.sha256(word.encode()).digest()
            for n in range(0, min(len(digest), 8)):
                vector[int.from_bytes(digest[n:n + 2], "big") % self.dim] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]


class FakeSpeaker:
    """The `fake` speaker: a short tone with letter timings, the shape Kokoro returns."""

    has_timings = True

    def __init__(self, rate=24000):
        self.rate = rate

    def speak(self, text, **_voice):
        seconds = max(0.4, min(2.5, len(text) / 35))
        t = np.arange(int(self.rate * seconds)) / self.rate
        sound = (0.25 * np.sin(2 * np.pi * 180 * t)).astype("<i2").tobytes()
        letters = [c for c in text.lower() if c.isalpha()][:12] or ["a"]
        step = seconds / len(letters)
        words = [(c, n * step, (n + 1) * step) for n, c in enumerate(letters)]
        return sound, self.rate, words


class FakeTranscriber:
    """The `fake` transcriber: one fixed sentence per call, with the timings of one word."""

    def __init__(self, text="I finished the invoice app screen today."):
        self.text = text

    def transcribe(self, pcm, sample_rate):
        return self.text, [("today", 1.0, 1.4)]


FAKES = {"llm": FakeLLM, "embedder": FakeEmbedder, "speaker": FakeSpeaker, "transcriber": FakeTranscriber}


def provider(port, cfg):
    """The fake for one port, or None when the config binds a real one."""
    from jinx_runtime.modules import binding
    if binding(cfg, port) != "fake":
        return None
    if port == "embedder":
        return FakeEmbedder((cfg.get("models", {}).get("embed") or {}).get("dim", 384))
    return FAKES[port]()
