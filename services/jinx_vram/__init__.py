"""The residency broker: one config for an 8 GB card and a 12 GB one.

Every role in `models:` names weights. Whether those weights fit is a property of the laptop, not of
the role, and the old code answered it three times in three places (the queue's `_ready`, the memory
fallback, the dream cycle). The broker answers it once:

  * **fits** — the card has room, so the role gets its own weights;
  * **fits-or-smaller** — it does not, so the role takes the smallest model that does, and says so;
  * **needs-eviction** — nothing smaller fits, but something idle can go first (never a role in
    `never_evict`, never one that is answering now);
  * **release after idle** — once a conversation has been quiet for
    `residency.release_after_idle_minutes`, the card goes back to whatever else wants it.

The broker never loads or unloads anything itself: it reads what is loaded and says what to do, so
it can be tested without a GPU, and the caller keeps the authority (and the error messages).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

log = logging.getLogger("jinx")

DEFAULT_CAPACITY_MB = 8192


@dataclass(frozen=True)
class Choice:
    """What the broker decided: the weights to use, why, and what must be unloaded first."""

    model: str
    role: str
    reason: str                       # loaded | fits | fits-or-smaller | needs-eviction | unknown-size
    evict: tuple = ()
    smaller_than: str = ""

    @property
    def degraded(self) -> bool:
        return self.reason in ("fits-or-smaller", "unknown-size")

    def describe(self) -> str:
        if self.reason == "fits-or-smaller":
            return f"{self.model} instead of {self.smaller_than}: it does not fit on this card"
        if self.evict:
            return f"{self.model} after unloading {', '.join(self.evict)}"
        return f"{self.model} ({self.reason})"


def _size(entry) -> float:
    return float(entry.get("size_vram") or 0)


class Broker:
    """Roles, estimates and one card. `loaded` is the only thing that touches the machine."""

    def __init__(self, models, residency=None, loaded=None):
        self.models = models or {}
        self.cfg = residency or {}
        self.loaded = loaded                        # async callable -> [{"name","size","size_vram"}]
        self.estimates = {str(k): float(v) for k, v in (self.cfg.get("estimates_mb") or {}).items()}

    # ---------- reading ----------
    @property
    def capacity(self) -> float:
        return float(self.cfg.get("vram_mb") or DEFAULT_CAPACITY_MB)

    def protected(self) -> set:
        """The model names that must never be unloaded: the roles named in `never_evict`."""
        return {self.models[r]["name"] for r in (self.cfg.get("never_evict") or []) if r in self.models}

    def estimate(self, role) -> float | None:
        spec = self.models.get(role) or {}
        if role in self.estimates:
            return self.estimates[role]
        name = spec.get("name")
        if name in self.estimates:
            return self.estimates[name]
        if spec.get("vram_mb"):
            return float(spec["vram_mb"])
        return None

    def _by_name(self, name):
        return next((r for r, spec in self.models.items() if spec.get("name") == name), None)

    def _free(self, loaded, capacity=None) -> float:
        return (capacity or self.capacity) - sum(_size(m) for m in loaded)

    # ---------- deciding ----------
    async def plan(self, role, running=()) -> Choice:
        """What to load for this role, given what is already on the card.

        Order: what is loaded, what fits, what fits after unloading something idle, what is the
        smallest thing at all. The model the user is talking to is in `never_evict`, so it is never
        the thing that gets unloaded.
        """
        spec = self.models.get(role)
        if not spec:
            raise KeyError(f"{role} is not a role in models:")
        name = spec["name"]
        loaded = list(await self.loaded()) if self.loaded else []
        names = {m["name"] for m in loaded}
        if name in names:
            here = next(m for m in loaded if m["name"] == name)
            if here.get("size") and _size(here) < float(here["size"]):
                # Partly on the card: the honest answer is the small model, not a slower big one.
                smaller = self._smallest_fitting(self.capacity, own=name)      # unloading it frees it
                if smaller:
                    return Choice(smaller, role, "fits-or-smaller", smaller_than=name)
            return Choice(name, role, "loaded")
        needed = self.estimate(role)
        if not needed:
            return Choice(name, role, "unknown-size")           # no estimate: trust the config
        free = self._free(loaded)
        if needed <= free:
            return Choice(name, role, "fits")
        evict = tuple(m["name"] for m in loaded
                      if m["name"] not in self.protected() and m["name"] not in running)
        freed = sum(_size(m) for m in loaded if m["name"] in evict)
        if evict and needed <= free + freed:
            return Choice(name, role, "needs-eviction", evict=evict)
        smaller = self._smallest_fitting(free, own=name)
        if smaller:
            return Choice(smaller, role, "fits-or-smaller", smaller_than=name)
        return Choice(self._smallest_model(), role, "fits-or-smaller", smaller_than=name)

    def _smallest_fitting(self, budget, own, running=()) -> str:
        """The smallest other model whose estimate fits in `budget` MB. Empty when none does."""
        candidates = sorted((size, spec["name"]) for other, spec in self.models.items()
                            if spec.get("name") != own and (size := self.estimate(other)) is not None
                            and spec["name"] not in running)
        for size, name in candidates:
            if size <= budget:
                return name
        return ""

    def _smallest_model(self) -> str:
        sized = sorted((size, spec["name"]) for role, spec in self.models.items()
                       if (size := self.estimate(role)) is not None)
        return sized[0][1] if sized else next(iter(self.models.values()))["name"]

    # ---------- the card goes back ----------
    async def release_idle(self, seen, now=None, running=()) -> list:
        """The models quiet for longer than the config says, newest name last. Never a protected one.

        `seen` is {model name: last time it was used}. The caller unloads what is returned; the
        broker does not, because only the caller knows whether a turn is in flight.
        """
        minutes = self.cfg.get("release_after_idle_minutes")
        if not minutes:
            return []
        import time
        now = time.time() if now is None else now
        limit = float(minutes) * 60
        loaded = [m["name"] for m in (await self.loaded() if self.loaded else [])]
        out = [name for name in loaded
               if name not in self.protected() and name not in running
               and now - float(seen.get(name, now)) >= limit]
        return out
