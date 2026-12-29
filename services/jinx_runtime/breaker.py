"""One breaker per dependency, so a dead neighbour costs a message instead of a stalled turn.

After `failures` errors inside `window_seconds`, the breaker opens for `open_seconds` and every
call fails at once with E_BUSY instead of waiting for its own timeout. The window is per instance,
so a container restart is a fresh start.
"""
import logging
import time
from collections import deque

from jinx_runtime.errors import Fault

log = logging.getLogger("jinx")


class Breaker:
    def __init__(self, failures=5, window_seconds=60, open_seconds=300, what="the dependency",
                 clock=None):
        self.failures, self.window, self.open_for, self.what = failures, window_seconds, open_seconds, what
        self.clock = clock or time.monotonic
        self.times: deque = deque()
        self.open_until = 0.0

    def check(self) -> None:
        """Raises E_BUSY while it is open. Call it before asking the dependency anything."""
        self._drop_old()
        if (wait := self.open_until - self.clock()) > 0:
            raise Fault("E_BUSY", f"{self.what.capitalize()} keeps failing. Next try in "
                                  f"{max(1, round(wait / 60))} min.")

    def record_failure(self) -> None:
        now = self.clock()
        self.times.append(now)
        self._drop_old(now)
        if len(self.times) >= self.failures:
            self.times.clear()
            self.open_until = now + self.open_for
            log.error("breaker: %s failed %d times, pausing for %d s", self.what, self.failures, self.open_for)

    def record_success(self) -> None:
        self.times.clear()

    def is_open(self) -> bool:
        return self.open_until > self.clock()

    def state(self) -> dict:
        return {"open": self.is_open(), "failures": len(self.times), "what": self.what}

    def _drop_old(self, now=None) -> None:
        now = self.clock() if now is None else now
        while self.times and self.times[0] < now - self.window:
            self.times.popleft()
