"""The standing half of a prompt, compiled once per session and reused until the memory changes.

Every turn asks the same two questions before it asks anything new: which principles are in force,
and which of them touch this message. A chat turn is a *message*, and messages are written every
turn — so the version that invalidates this cache counts the writes that are not messages (ideas,
principles, decisions). Talk all evening about the same principles and the block stays compiled and
byte-identical, which is also what lets Ollama reuse its prefill (B8). Save one idea and it is
compiled again on the next turn.

What is deliberately *not* cached: the search for this message's words. That answer depends on the
message, and a stale answer is worse than a slow one.
"""
from __future__ import annotations

from collections import OrderedDict


def write_version(db) -> int:
    """A counter that only ever grows: the highest revision that was not a chat message.

    Messages are excluded on purpose: one is written every turn, and a version that moves every turn
    would make the compiler useless.
    """
    row = db.execute("SELECT max(rev) AS rev FROM ops WHERE entity != 'messages'").fetchone()
    return int((row or {"rev": None})["rev"] or 0)


class ContextCache:
    """Compiled session context by (session, write version). Bounded, oldest first, tiny by design."""

    def __init__(self, limit: int = 64):
        self.limit = int(limit)
        self._items: "OrderedDict[tuple, tuple]" = OrderedDict()      # (session, version) -> (value, used)
        self.computed = 0
        self.reused = 0

    def __len__(self) -> int:
        return len(self._items)

    def compiled(self, session, version, build):
        """Returns (value, reused). `build` runs only when this session has not been seen at this version."""
        key = (session, int(version))
        if (hit := self._items.get(key)) is not None:
            self._items.move_to_end(key)
            self.reused += 1
            return hit, True
        value = build()
        self.computed += 1
        self._items[key] = value
        self._items.move_to_end(key)
        while len(self._items) > self.limit:
            self._items.popitem(last=False)
        self.forget_older(session, version)
        return value, False

    def forget_older(self, session, version):
        """A session only ever needs its newest version; the older ones are dead weight."""
        for key in [k for k in self._items if k[0] == session and k[1] < int(version)]:
            self._items.pop(key, None)

    def invalidate(self, session=None):
        """Drop one session's compiled context (or all of them) after a write outside the log."""
        for key in [k for k in self._items if session is None or k[0] == session]:
            self._items.pop(key, None)
