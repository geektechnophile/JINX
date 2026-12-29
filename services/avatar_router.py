"""The local avatar backend: the Jinx UI's WebSocket contract, answered by the local LLM.

It speaks the protocol of clients/desktop-ui/docs/BACKEND_CONTRACT.md at
ws://<laptop>:8765/avatar — session, conversation, transcript, one speech message per
sentence, replyEnd — and never the hardcoded replies of the demo backend. Replies come
from the local model through the brain (POST /internal/v1/llm) as a real multi-turn
conversation: the session keeps its history, the persona and mood colour the prompt,
and body orders ("walk", "sit", "stop", ...) move the avatar before the answer.

Voice both ways goes through the local voice service: POST /v1/voice/speak turns each
sentence into sound plus lip timings (served back as a wav at /audio/<id>.wav), and
POST /v1/voice/transcribe turns recorded microphone audio into the user's words.
Nothing here calls the internet.

UI to backend: hello, userText, userSpeechStart, userSpeechEnd, cancel, playback, persona, voice, clearData.
Brain to backend: POST /internal/v1/avatar/event (mood/persona/intensity) -> emotion events.
Run: python services/avatar_router.py           (or in the JINX compose stack)
"""
import asyncio
import base64
import contextlib
import hashlib
from collections import OrderedDict
import json
import os
import re
import struct
import time
import uuid

import httpx
import jinx_ladder
from pydantic import BaseModel, Field
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

HOST = os.environ.get("AVATAR_HOST", "0.0.0.0")
PORT = int(os.environ.get("AVATAR_PORT", "8765"))
BRAIN = os.environ.get("BRAIN_URL", "http://brain:8000")
VOICE = os.environ.get("VOICE_URL", "http://voice:8000")

from jinx_contract.vocabulary import EMOTIONS, VISEMES   # one source, generated into protocol.ts
MOOD_EMOTION = {"calm": "neutral", "idle": "neutral", "speaking": "neutral", "thinking": "confused",
                "walking": "neutral", "listening": "neutral", "excited": "excited", "happy": "happy",
                "joy": "laughing", "laughing": "laughing", "angry": "angry", "furious": "angry",
                "sleeping": "sad", "tired": "sad", "sad": "sad"}
PERSONA_LINE = {"jinx": "You are JINX, a brilliant, warm, quick-witted assistant in the classic tradition: "
                          "helpful, lightly humorous, always on the user's side.",
                "architect": "You are Jinx, the architect persona: precise, dry, constructive.",
                "skeptic": "You are Jinx, the skeptic persona: careful, questioning, honest.",
                "lateral": "You are Jinx, the lateral persona: playful, associative, surprising.",
                "deadpool": "You are Jinx, the deadpool persona: sarcastic and funny, but still helpful."}
COMPANION = (" Jinx is an autonomous companion who remembers this conversation and refers back to it "
             "when it helps. Answer in one to three short sentences, spoken aloud. No lists.")

# The mouth shapes of voice.lip -> the visemes of the UI contract.
SHAPE_VISEME = {"rest": "sil", "closed": "MBP", "teeth": "FV", "tongue": "TH",
                "wide": "EE", "open": "AA", "round": "OH", "relaxed": "EH"}

# How the words sound -> the face. Counted per sentence, so expressions move while she talks.
EMO_WORDS = {"laughing": ("haha", "lol", "lmao", "funny", "joke"),
             "sad": ("sorry", "sad", "unfortunately", "afraid", "lost", "failed", "wrong", "mistake"),
             "angry": ("angry", "furious", "unacceptable", "hate", "broken", "never again"),
             "confused": ("hmm", "maybe", "perhaps", "unclear", "depends", "unsure", "wonder"),
             "excited": ("amazing", "awesome", "great", "excited", "wow", "perfect", "brilliant",
                         "wonderful", "congrat", "let's go"),
             "happy": ("glad", "happy", "love", "nice", "good", "welcome", "please", "thanks", "sure")}


def emotion_for(text: str, default: str = "neutral") -> str:
    low = (text or "").lower()
    best, hits = default, 0
    for emo, words in EMO_WORDS.items():
        n = sum(low.count(w) for w in words)
        if n > hits:
            best, hits = emo, n
    return best

# Body orders the avatar obeys while it answers: (what the user said, what the body does).
ACTIONS = [
    (r"\b(walk|walks|walking|go for a walk|take a walk)\b", [("posture", "walking")]),
    (r"\b(stop|halt|freeze)\b", [("posture", "standing"), ("gesture", "stopPalm")]),
    (r"\b(stand|stand up|get up)\b", [("posture", "standing")]),
    (r"\b(sit|sit down)\b", [("posture", "sitting")]),
    (r"\b(sleep|go to sleep|fall asleep)\b", [("posture", "sleeping")]),
    (r"\b(wake|wake up)\b", [("posture", "standing")]),
    (r"\b(turn around|spin|turn)\b", [("posture", "turning")]),
    (r"\b(lean)\b", [("posture", "leaning")]),
    (r"\b(bend|bend down|pick up)\b", [("posture", "bending")]),
    (r"\b(wave)\b", [("gesture", "wave")]),
    (r"\b(dance|celebrate)\b", [("gesture", "celebrate")]),
    (r"\b(shrug)\b", [("gesture", "shrug")]),
]


def one_sentence(text: str) -> str:
    first = re.split(r"(?<=[.!?])\s", (text or "").strip())[0] if text else ""
    return first[:137] + "..." if len(first) > 140 else first


async def said_already(text):
    """A reply that is already written, as the same async iterator the streaming path yields."""
    for part in sentences(text):
        yield part


def next_sentence(text: str):
    """The first finished sentence in the buffer, or None: her voice starts at the full stop."""
    match = SENTENCE_END.search(text)
    return text[:match.end()].strip() if match else None


def sentences(text: str):
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if p.strip()]
    return parts or (["..."] if text else [])


def actions_for(text: str):
    """The body orders inside the user's words, in the order they appear."""
    found = []
    for pattern, moves in ACTIONS:
        if re.search(pattern, text, re.IGNORECASE):
            found.extend(m for m in moves if m not in found)
    return found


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


class MoodIn(BaseModel):
    """What the brain pushes after every face change."""
    mood: str = "calm"
    persona: str = "architect"
    intensity: float = Field(default=0.5, ge=0.0, le=1.0)
    caption: str = ""


SENTENCE_END = re.compile(r"[.!?…](?=\s|$)")


class Session:
    def __init__(self, ws, sid):
        self.ws, self.sid, self.seq = ws, sid, 0
        self.cancelled: set[str] = set()
        self.history: list = []            # the running conversation, for the model
        self.greeted = False               # one hello per session, spoken first
        self.voice_note = False            # one "captions only" notice per session
        self.voice = None                  # a voice catalog id (voice/voices.py), or the default
        host = getattr(ws, "headers", {}).get("host") or f"127.0.0.1:{PORT}"
        self.base = f"http://{host}"

    async def send(self, kind, payload):
        self.seq += 1
        await self.ws.send_text(json.dumps({
            "v": 1, "sessionId": self.sid, "seq": self.seq, "ts": int(time.time() * 1000),
            "type": kind, "payload": payload}))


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


class Router:
    def __init__(self):
        self.sessions: set[Session] = set()
        self.mood = MoodIn()
        self.audio = AudioClips()          # bounded: see AudioClips
        self.speech = SpeechCache()        # text+voice -> wav, so a repeated sentence is instant
        self.streaming = True              # ask the brain for the answer as it is written
        self.http = httpx.AsyncClient(timeout=30)
        self.last_greet = 0.0              # reconnects must not say hello twice in a row

    async def broadcast(self, kind, payload):
        for s in list(self.sessions):
            try:
                await s.send(kind, payload)
            except Exception:
                self.sessions.discard(s)

    def emotion(self) -> str:
        return MOOD_EMOTION.get(self.mood.mood.strip().lower(), "neutral")

    def use_persona(self, name: str) -> str:
        """The persona the model answers as (settings in the UI, or the brain's mood push)."""
        name = (name or "").strip().lower()
        if name in PERSONA_LINE:
            self.mood = self.mood.model_copy(update={"persona": name})
        return self.mood.persona

    def use_voice(self, name: str):
        """The voice that speaks this session's turns (settings in the UI).

        Any short id is accepted — the voice service owns the catalog and falls back to the
        configured default for ids it does not know.
        """
        name = (name or "").strip().lower()
        return name[:64] or None

    def prompt(self, text: str, persona: str, history=()) -> list:
        """The one prompt shape both calls use: the persona, the last turns, then the message."""
        system = PERSONA_LINE.get(persona, PERSONA_LINE["architect"]) + COMPANION
        messages = [{"role": h["role"], "content": h["content"]} for h in (history or [])[-12:]]
        messages.append({"role": "user", "content": f"{system}\n\n{text}"})
        return messages

    async def llm_reply(self, text: str, persona: str, history=()) -> str:
        """One local model call per turn — dynamic behavior, no canned lines."""
        r = await self.http.post(f"{BRAIN}/internal/v1/llm", json={
            "messages": self.prompt(text, persona, history), "role": "day", "priority": 2, "max_tokens": 220})
        r.raise_for_status()
        return (r.json().get("text") or "").strip() or "Say that again?"

    async def llm_sentences(self, text: str, persona: str, history=()):
        """The answer sentence by sentence, while the model is still writing it.

        The first sound then starts after the first sentence instead of after the last one. Any
        failure before a single sentence was spoken falls back to the plain call, so a brain without
        the streaming route (or a stream that dies) still answers.
        """
        said = False
        if self.streaming:
            try:
                async with self.http.stream("POST", f"{BRAIN}/internal/v1/llm/stream",
                                            timeout=httpx.Timeout(180, connect=3),
                                            json={"messages": self.prompt(text, persona, history),
                                                  "role": "day", "priority": 2, "max_tokens": 220}) as r:
                    if r.status_code != 200:
                        raise RuntimeError(f"stream answered {r.status_code}")
                    buffer = ""
                    async for line in r.aiter_lines():
                        if not line:
                            continue
                        part = json.loads(line)
                        if part.get("error"):
                            raise RuntimeError(str(part["error"].get("code")))
                        buffer += part.get("text") or ""
                        while (end := SENTENCE_END.search(buffer)) is not None:
                            sentence, buffer = buffer[:end.end()].strip(), buffer[end.end():]
                            if sentence:              # never a bare full stop on its own
                                said = True
                                yield sentence
                    if (rest := buffer.strip()):
                        said = True
                        yield rest
                    return
            except Exception:                     # noqa: BLE001 - the plain call below is the fallback
                if said:                          # half an answer already spoken: do not start over
                    return
        for part in sentences(await self.llm_reply(text, persona, history)):
            yield part

    async def speak(self, sentence: str, base: str = "", voice=None):
        """Real audio + lip timings from the local voice service; captions only otherwise."""
        key = hashlib.sha256(f"{voice or ''}|{sentence}".encode()).hexdigest()[:32]
        if (hit := self.speech.get(key)) is not None:          # said this before, in this voice
            wav, dur, vis = hit
            aid = uuid.uuid4().hex
            self.audio.put(aid, wav)
            return f"{base or f'http://127.0.0.1:{PORT}'}/audio/{aid}.wav", dur, vis
        try:
            r = await self.http.post(f"{VOICE}/v1/voice/speak", json={"text": sentence, "voice": voice})
            if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
                wav, dur, vis = parse_speech_chunk(r.json(), base)
                if wav:
                    self.speech.put(key, (wav, dur, vis))
                    aid = uuid.uuid4().hex
                    self.audio.put(aid, wav)
                    return f"{base or f'http://127.0.0.1:{PORT}'}/audio/{aid}.wav", dur, vis
        except Exception:
            pass
        return None, max(0.6, len(sentence) * 0.055), []

    async def _emit(self, s: Session, rid: str, parts):
        """Speaks each sentence as it arrives, then closes the reply. parts is an async iterator."""
        said = await self._speak(s, rid, parts)
        s.cancelled.discard(rid)
        await s.send("replyEnd", {"replyId": rid, "cancelled": False})
        await s.send("conversation", {"state": "idle"})
        return said

    async def _speak(self, s: Session, rid: str, parts) -> list:
        """The loop itself: one speech message per sentence, as soon as it is ready."""
        base_emotion = self.emotion() if self.emotion() in EMOTIONS else "neutral"
        said, i = [], -1
        async for part in parts:
            if rid in s.cancelled or "__all__" in s.cancelled:
                break
            said.append(part)
            i += 1
            if rid in s.cancelled or "__all__" in s.cancelled:
                break
            if self.mood.persona == "deadpool":
                part = one_sentence(part)          # the cap, in code
            url, dur, vis = await self.speak(part, s.base, s.voice)
            if url is None and not s.voice_note:    # say once that the lips are waiting for the voice
                s.voice_note = True
                await s.send("error", {"code": "E_VOICE",
                                       "message": jinx_ladder.NOTE["voice"],
                                       "recoverable": True})
            await s.send("speech", {"replyId": rid, "index": i, "text": part, "audioUrl": url,
                                    "duration": round(dur, 2), "visemes": vis, "words": [],
                                    "emotion": emotion_for(part, base_emotion),
                                    "intensity": self.mood.intensity})
            if url:
                self.audio.claim(url, rid, i)
        return said

    async def answer(self, s: Session, text: str):
        rid = "r" + uuid.uuid4().hex[:8]
        await s.send("conversation", {"state": "thinking"})
        acts = actions_for(text)
        prompt = text
        if acts:
            did = ", ".join(f"{k} {n}" for k, n in acts)
            prompt = f"{text}\n\n[You just did this in the room: {did}. Stay in character and answer the words.]"
        for kind, name in acts:                     # the body moves before the mouth
            await s.send(kind, {"posture": name} if kind == "posture" else {"name": name})
        try:
            # Sentence by sentence: her first sound no longer waits for the last word of the answer.
            said = await self._emit(s, rid, self.llm_sentences(prompt, self.mood.persona, s.history))
        except Exception:
            await s.send("error", {"code": "E_MODEL", "message": "The local model is not answering.",
                                   "recoverable": True})
            await s.send("conversation", {"state": "idle"})
            return
        s.history += [{"role": "user", "content": text}]
        if said:
            s.history += [{"role": "assistant", "content": " ".join(said)}]
        s.history = s.history[-16:]

    async def hear(self, s: Session, pcm_b64: str):
        """The microphone's audio becomes the user's words, then the same dynamic answer."""
        try:
            r = await self.http.post(f"{VOICE}/v1/voice/transcribe", json={"pcm": pcm_b64})
            r.raise_for_status()
            text = (r.json().get("text") or "").strip()
        except Exception:
            await s.send("error", {"code": "E_EAR", "message": "The voice service could not listen.",
                                   "recoverable": True})
            await s.send("conversation", {"state": "idle"})
            return
        if not text:
            await s.send("conversation", {"state": "idle"})
            return
        await s.send("transcript", {"text": text, "final": True})
        await self.answer(s, text)

    async def greet(self, s: Session):
        """The autonomous companion says hello first — once per session, never over the user."""
        now = time.time()
        if s.greeted or now - self.last_greet < 240:      # a reconnect must not greet twice
            return
        s.greeted = True
        self.last_greet = now
        past = s.history[-2:] if s.history else []
        hint = ("They are back; pick up the thread of the history if there is one." if past
                else "They just opened the app.")
        try:
            reply = await self.llm_reply(f"{hint} Greet them warmly in one short sentence.",
                                        self.mood.persona, s.history)
        except Exception:
            return
        if s.history:                                     # they started talking first: stay quiet
            return
        await self._emit(s, "r" + uuid.uuid4().hex[:8], said_already(reply))


router = Router()

# Said often and never worth waiting for: made once at startup, then instant (SpeechCache).
FILLERS = ("Mm-hmm.", "One moment.")


async def warm():
    """Synthesize the fillers while nobody is waiting, so the first "mm-hmm" is not a round trip."""
    for line in FILLERS:
        try:
            await router.speak(line, base="")
        except Exception:                             # noqa: BLE001 - the voice service may still be starting
            return


@contextlib.asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(warm())                # after the socket is listening, not before
    yield
    task.cancel()


async def avatar_ws(ws: WebSocket):
    await ws.accept()
    s = Session(ws, uuid.uuid4().hex[:10])
    router.sessions.add(s)
    await s.send("session", {"conversation": "idle", "posture": "standing",
                             "emotion": router.emotion() if router.emotion() in EMOTIONS else "neutral",
                             "brain": "local"})
    try:
        while True:
            raw = await ws.receive_text()
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            kind = m.get("type")
            if kind == "hello":
                if isinstance(m.get("persona"), str):
                    router.use_persona(m["persona"])
                if isinstance(m.get("voice"), str):
                    s.voice = router.use_voice(m["voice"])
                await s.send("session", {"conversation": "idle", "posture": "standing",
                                         "emotion": "neutral", "brain": "local"})
                asyncio.create_task(router.greet(s))
            elif kind == "userText":
                # no transcript echo: the UI already shows what the user typed (voice gets one)
                text = str(m.get("text", ""))[:2000]
                if text.strip():
                    s.cancelled.clear()                     # Stop ends the old turn, never the new one
                    asyncio.create_task(router.answer(s, text))
            elif kind == "persona":
                router.use_persona(str(m.get("persona", "")))
            elif kind == "voice":
                s.voice = router.use_voice(str(m.get("voice", "")))
            elif kind == "userSpeechStart":
                await s.send("conversation", {"state": "listening"})
            elif kind == "userSpeechEnd":
                audio = m.get("audio") or {}
                b64 = str(audio.get("base64") or "")
                if b64:
                    s.cancelled.clear()
                    await s.send("conversation", {"state": "thinking"})
                    asyncio.create_task(router.hear(s, b64))
                else:
                    await s.send("conversation", {"state": "idle"})
            elif kind == "cancel":
                s.cancelled |= {p for p in re.findall(r"r[0-9a-f]{8}", json.dumps(m))}
                s.cancelled.add("__all__")
            elif kind == "playback":
                if m.get("phase") == "finished":          # played: the wav is not needed any more
                    router.audio.free(str(m.get("replyId", "")), int(m.get("index", -1)))
            elif kind == "clearData":
                s.cancelled.clear()
                s.history.clear()
                router.audio.free_all()
    except (WebSocketDisconnect, Exception):
        router.sessions.discard(s)


async def post_event(request: Request):
    """The brain's face/mood bridge: the same stream the UI listens to."""
    body = MoodIn(**(await request.json()))
    router.mood = body
    emotion = MOOD_EMOTION.get(body.mood.strip().lower(), "neutral")
    await router.broadcast("emotion", {"emotion": emotion, "intensity": body.intensity})
    if body.caption:
        await router.broadcast("transcript", {"text": body.caption, "final": True})
    return JSONResponse({"ok": True, "emotion": emotion})


async def get_state(_: Request):
    return JSONResponse({"mood": router.mood.model_dump(), "sessions": len(router.sessions),
                         "clips": len(router.audio), "clip_bytes": router.audio.bytes,
                         "phrases": len(router.speech)})


async def get_audio(request: Request):
    data = router.audio.get(request.path_params["id"])     # None when it expired
    if not data:
        return JSONResponse({"error": "gone"}, 404)
    # The UI runs on another port (vite preview / electron): it must be allowed to fetch the sound.
    return Response(content=data, media_type="audio/wav",
                    headers={"Access-Control-Allow-Origin": "*"})


async def healthz(_: Request):
    """The container healthcheck (jinx_runtime.health, with HEALTH_PORT=8765): the router is listening."""
    return JSONResponse({"ok": True, "sessions": len(router.sessions), "clips": len(router.audio)})


app = Starlette(lifespan=lifespan, routes=[
    WebSocketRoute("/avatar", avatar_ws),
    Route("/internal/v1/avatar/event", post_event, methods=["POST"]),
    Route("/internal/v1/avatar/state", get_state, methods=["GET"]),
    Route("/healthz", healthz, methods=["GET"]),
    Route("/audio/{id}.wav", get_audio, methods=["GET"]),
])

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
