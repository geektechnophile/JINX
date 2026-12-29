"""The ladder: every port has a weaker way to answer, and the user is told which one spoke.

A port that can only fail turns one dead dependency into a dead turn. Each rung is a way to answer
the same question — meaning before words, the small model before none, captions before silence —
and the first rung that answers wins. The rungs that were passed over are kept, so a degraded
answer is never a silent one.

Nothing here knows about a service: it is a shape, and the callers name their own rungs.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Sequence

log = logging.getLogger("jinx")

# What the user hears when a port has fallen to a weaker rung. Short, true, no apology loop.
NOTE = {
    "memory": "The index is resting, so I searched my words only.",
    "brain": "The big model is busy, so the small one answered.",
    "voice": "The voice is not available right now — captions only.",
    "avatar": "I cannot speak out loud, so the words are on screen.",
}


@dataclass(frozen=True)
class Outcome:
    """What a ladder produced: the value, the rung that served it, and what was passed over."""

    value: Any
    rung: str
    port: str = ""
    fell_from: tuple[str, ...] = ()

    @property
    def degraded(self) -> bool:
        return bool(self.fell_from)

    @property
    def note(self) -> str:
        """The line the user gets when a weaker rung answered: which port, not which rung."""
        return NOTE.get(self.port, "") if self.fell_from else ""


@dataclass
class Ladder:
    """The rungs for one port, tried in order. A failing rung is recorded, never fatal."""

    port: str
    rungs: Sequence[tuple[str, Callable[..., Awaitable[Any]]]]
    errors: list[tuple[str, BaseException]] = field(default_factory=list)

    async def call(self, *args, **kwargs) -> Outcome:
        fell: list[str] = []
        for name, rung in self.rungs:
            try:
                value = await rung(*args, **kwargs)
            except Exception as e:                       # noqa: BLE001 - the next rung is the point
                fell.append(name)
                self.errors.append((name, e))
                log.warning("%s: rung %s failed (%s), trying the next one", self.port, name, type(e).__name__)
                continue
            if fell:
                log.warning("%s answered on the %s rung after %s", self.port, name, ", ".join(fell))
            return Outcome(value=value, rung=name, port=self.port, fell_from=tuple(fell))
        raise self.errors[-1][1] if self.errors else RuntimeError(f"{self.port}: no rungs")


def headers(outcome: Outcome) -> dict[str, str]:
    """The honest response headers: which rung answered, and that the answer is a weaker one."""
    out = {"x-ladder": outcome.rung}
    if outcome.degraded:
        out["x-degraded"] = ",".join(outcome.fell_from)
    return out
