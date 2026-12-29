"""The interfaces a module fills, as Protocols: no base class to inherit, just a shape.

`voice.speak` already dispatches on `spec.engine`, `agent.tools` is a dict of `Tool`, and the
avatar maps voice timings to visemes. Those are ports that were never written down. Writing them
down costs nothing at run time (a Protocol is only a type) and gives three things:

  * a new engine or tool can be checked against the shape with one `isinstance`,
  * the tests assert conformance instead of trusting the call site,
  * A4 can resolve a provider by name without importing every implementation.

Nothing here imports a service: the contract only describes.
"""
from typing import Any, Protocol, runtime_checkable
from collections.abc import Iterator, Sequence


@runtime_checkable
class Speaker(Protocol):
    """One text-to-speech engine. Kokoro and espeak both answer this."""

    def speak(self, text: str, **settings: Any) -> tuple:
        """-> (pcm as s16le bytes, sample rate, timings or None)."""


@runtime_checkable
class Transcriber(Protocol):
    """Speech to text: audio in, words out."""

    def transcribe(self, pcm: bytes, **settings: Any) -> str: ...


@runtime_checkable
class Tool(Protocol):
    """One thing the agent may do. The Glass Wall keeps this list read/write on the memory only."""

    name: str
    description: str
    undoable: bool
    run: Any                       # the function itself: agent.tools.Tool stores it as a field


@runtime_checkable
class Embedder(Protocol):
    """Text in, unit-length vectors out, one per text and in the same order."""

    def __call__(self, texts: Sequence[str]) -> list: ...


@runtime_checkable
class VisemeMapper(Protocol):
    """The bridge between a voice's own mouth shapes and the visemes the UI contract allows."""

    def __call__(self, timings: Sequence[dict]) -> Iterator[tuple]: ...


@runtime_checkable
class Choreographer(Protocol):
    """Reply text and mood in, the body plan out: posture, gestures, expressions."""

    def __call__(self, text: str, mood: dict) -> dict: ...
