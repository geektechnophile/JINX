"""The speech side of a voice UI, with no opinion about which engine made the sound.

Four things every talking avatar needs and each one writes badly once: raw PCM into a playable wav,
the engine's own mouth shapes into the visemes a client contract allows, a bounded cache of the sound
already made, and a bounded set of clips waiting to be played. None of it imports a service; the
service imports it.
"""
from __future__ import annotations

import base64
import struct
import time
from collections import OrderedDict

# The mouth shapes of a voice engine -> the visemes of the UI contract.
SHAPE_VISEME = {"rest": "sil", "closed": "MBP", "teeth": "FV", "tongue": "TH",
                "wide": "EE", "open": "AA", "round": "OH", "relaxed": "EH"}


def wav_bytes(pcm: bytes, rate: int) -> bytes:
    """Raw s16le mono -> a playable wav (what the UI fetches from /audio/<id>.wav)."""
    header = (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " +
              struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) +
              b"data" + struct.pack("<I", len(pcm)))
    return header + pcm


def lips_to_visemes(lips):
    """voice.lip moves ({shape, at_ms, dur_ms}) -> contract visemes ([v, start_s, end_s])."""
    out = []
    for m in lips or []:
        v = SHAPE_VISEME.get(str(m.get("shape", "")), "EH")
        at = float(m.get("at_ms", 0)) / 1000.0
        end = at + max(0.01, float(m.get("dur_ms", 0)) / 1000.0)
        out.append([v, round(at, 3), round(end, 3)])
    return out


def parse_speech_chunk(data: dict, base: str):
    """A voice-service tts chunk -> (wav bytes, duration s, contract visemes), or (None, 0, [])."""
    try:
        pcm = base64.b64decode(data.get("audio") or "")
        if not pcm:
            return None, 0.0, []
        rate = int(data.get("sample_rate") or 24000)
        dur = float(data.get("audio_ms") or len(pcm) / 2 / rate) / 1000.0
        return wav_bytes(pcm, rate), dur, lips_to_visemes(data.get("lips"))
    except Exception:
        return None, 0.0, []


class AudioClips:
    """The wav files that are waiting to be played, newest last.

    Bounded on purpose. Every spoken sentence used to stay in RAM until the container
    restarted, so a long conversation grew without limit. A clip now leaves when the UI
    says it has played it (the contract's ``playback`` command), when it is older than
    ``ttl``, or when either cap is reached — oldest first.
    """

    def __init__(self, limit: int = 12, max_bytes: int = 24 * 1024 * 1024, ttl: float = 300.0):
        self.limit, self.max_bytes, self.ttl = limit, max_bytes, ttl
        self.bytes = 0
        self._items: "OrderedDict[str, list]" = OrderedDict()   # id -> [added, wav, replyId, index]

    def put(self, aid: str, wav: bytes, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if (old := self._items.pop(aid, None)) is not None:
            self.bytes -= len(old[1])
        self._items[aid] = [now, wav, "", -1]
        self.bytes += len(wav)
        self._trim(now)

    def claim(self, audio_url: str, reply_id: str, index: int) -> None:
        """Ties a stored clip to the sentence the UI knows it by, so it can be freed later."""
        aid = audio_url.rsplit("/", 1)[-1].removesuffix(".wav")
        if (item := self._items.get(aid)) is not None:
            item[2], item[3] = reply_id, index

    def get(self, aid: str, now: float | None = None) -> bytes | None:
        now = time.time() if now is None else now
        self._purge(now)
        item = self._items.get(aid)
        return item[1] if item else None

    def free(self, reply_id: str, index: int) -> int:
        """Drops the clips of one sentence (the UI played it). Returns how many went."""
        gone = [k for k, v in self._items.items() if v[2] == reply_id and v[3] == index]
        for k in gone:
            self._drop(k)
        return len(gone)

    def free_reply(self, reply_id: str) -> int:
        gone = [k for k, v in self._items.items() if v[2] == reply_id]
        for k in gone:
            self._drop(k)
        return len(gone)

    def free_all(self) -> None:
        self._items.clear()
        self.bytes = 0

    def __len__(self) -> int:
        return len(self._items)

    def _drop(self, aid: str) -> None:
        if (item := self._items.pop(aid, None)) is not None:
            self.bytes -= len(item[1])

    def _purge(self, now: float) -> None:
        for k in [k for k, v in self._items.items() if now - v[0] > self.ttl]:
            self._drop(k)

    def _trim(self, now: float) -> None:
        self._purge(now)
        while self._items and (len(self._items) > self.limit or self.bytes > self.max_bytes):
            self._drop(next(iter(self._items)))


class SpeechCache:
    """Sound already made for this text and this voice, so a repeated sentence costs nothing.

    The greeting, "say that again?", and the fillers are the same words every time; asking the
    voice service to synthesize them again is the slowest part of the first half second.
    """

    def __init__(self, limit: int = 32):
        self.limit = limit
        self._items: "OrderedDict[str, tuple]" = OrderedDict()      # key -> (wav, duration, visemes)

    def get(self, key: str):
        if (item := self._items.get(key)) is None:
            return None
        self._items.move_to_end(key)
        return item

    def put(self, key: str, value: tuple) -> None:
        self._items[key] = value
        self._items.move_to_end(key)
        while len(self._items) > self.limit:
            self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)
