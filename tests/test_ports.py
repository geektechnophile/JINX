"""A8: the contract matrix — every provider, against the port it fills.

A port is a shape in `jinx_contract/ports.py`. This file walks the matrix instead of trusting each
call site: replace Kokoro with a different engine, or the embedder with another model, and the
suite says which shape the replacement does not fill.

Two kinds of check, on purpose:
  * a real engine that needs weights is checked *structurally* (the methods it must have), because
    loading it in a test would need 200 MB of model files;
  * anything that can be built here (the fakes, the tools, the avatar's mapper) is also *called*,
    because a method with the right name and the wrong behaviour is the failure that matters.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "services")]

import avatar_router as ar                                                    # noqa: E402
import jinx_testkit.providers as fakes                                        # noqa: E402
from agent.tools import TOOLS                                                 # noqa: E402
from jinx_contract import ports                                               # noqa: E402
from jinx_contract.vocabulary import VISEMES                                  # noqa: E402
from jinx_runtime import modules                                              # noqa: E402
from memory.index import Embedder as RealEmbedder                             # noqa: E402
from voice.stt import WhisperSTT                                              # noqa: E402
from voice.tts import KokoroTTS                                               # noqa: E402

# port in config -> the Protocol that describes it. The llm port is a whole service (it answers on
# its own route), so it is not a Protocol: its shape is the brain's contract, tested in test_brain.
PORT_PROTOCOL = {"embedder": ports.Embedder, "speaker": ports.Speaker,
                 "transcriber": ports.Transcriber}


def test_every_port_bound_in_config_has_a_protocol_or_a_reason():
    bound = modules.PORTS
    assert set(PORT_PROTOCOL) <= set(bound)
    structural = {"index": "the Index class is a service, not a shape", "store": "SQLite only",
                  "llm": "an HTTP route, tested in test_brain"}
    assert set(bound) - set(PORT_PROTOCOL) == set(structural)


@pytest.mark.parametrize("port", sorted(PORT_PROTOCOL))
def test_the_fake_provider_fills_its_port(port):
    cfg = {"modules": {port: "fake"}, "models": {"embed": {"dim": 16}}}
    provider = fakes.provider(port, cfg)
    assert isinstance(provider, PORT_PROTOCOL[port])


def test_the_real_speakers_fill_the_speaker_port():
    for engine in (KokoroTTS, fakes.FakeSpeaker):
        assert callable(getattr(engine, "speak", None)), engine


def test_the_real_transcribers_fill_the_transcriber_port():
    for engine in (WhisperSTT, fakes.FakeTranscriber):
        assert callable(getattr(engine, "transcribe", None)), engine


def test_both_embedders_fill_the_embedder_port():
    assert callable(getattr(RealEmbedder, "__call__", None))
    assert isinstance(fakes.FakeEmbedder(8), ports.Embedder)


def test_the_fake_speaker_speaks_and_the_avatar_understands_it():
    """The matrix end to end: whatever the speaker returns, the mapper must accept it."""
    sound, rate, timings = fakes.FakeSpeaker().speak("hello there")
    assert isinstance(sound, bytes) and rate == 24000 and timings
    lips = [{"shape": "closed", "at_ms": 0, "dur_ms": 120}, {"shape": "unknown-shape", "at_ms": 120, "dur_ms": 80}]
    assert isinstance(ar.lips_to_visemes, ports.VisemeMapper)
    mapped = ar.lips_to_visemes(lips)
    assert [v[0] for v in mapped] == ["MBP", "EH"]                 # the fallback shape, not a crash
    assert all(v[0] in VISEMES for v in mapped)


def test_every_agent_tool_fills_the_tool_port():
    assert TOOLS
    for name, tool in TOOLS.items():
        assert isinstance(tool, ports.Tool)
        assert tool.name == name and isinstance(tool.undoable, bool) and tool.run is not None


def test_a_mood_moves_the_body_through_the_choreographer_shape():
    """The avatar's action table is the choreographer: commands in, body moves out."""
    plan = ar.actions_for("wave and stand up, then sleep")
    assert isinstance(plan, list) and plan
    assert {kind for kind, _ in plan} <= {"posture", "gesture"}
    assert isinstance(ar.actions_for, ports.Choreographer)
