"""Every call to another container goes through here: a named timeout, and a retry only where a
retry cannot hurt.

A single `timeout=30` says "wait half a minute for anything", which is the wrong number twice: a
connect to a container that is down should fail in a second, and a model answering a long prompt
needs minutes. Worse, `timeout=None` — a client that waits forever — turns one dead neighbour into a
request that never comes back, and the caller's own timeout is the only thing left.

So the timeouts have names, and each one is split into connect/read/write/pool. Retries exist for
the calls that are safe to repeat (a GET, a health probe) and are *not* offered for the ones that
are not (posting a turn to memory twice is two turns). The delay has jitter, so five services that
all lost the same neighbour do not come back in the same millisecond.
"""
from __future__ import annotations

import asyncio
import random
import time

import httpx

# name: (connect, read, write, pool). read=None means "as long as the model is writing".
TIMEOUTS = {
    "probe": (1.0, 2.0, 2.0, 1.0),          # health and readiness
    "fast": (2.0, 5.0, 5.0, 5.0),           # the agent, the avatar, tags of a loaded model
    "normal": (5.0, 30.0, 30.0, 5.0),       # memory: a search or a turn
    "slow": (5.0, 120.0, 30.0, 5.0),        # an embedding of a whole note, an index rebuild
    "stream": (5.0, None, 30.0, 5.0),       # a model answering token by token
}


def timeout(kind="normal") -> httpx.Timeout:
    try:
        connect, read, write, pool = TIMEOUTS[kind]
    except KeyError:
        raise ValueError(f"{kind!r} is not a timeout this stack has (the names are "
                         f"{', '.join(TIMEOUTS)})") from None
    return httpx.Timeout(connect=connect, read=read, write=write, pool=pool)


def client(base_url="", kind="normal", headers=None, **more) -> httpx.Client:
    """A client for a worker thread: one timeout, no proxy from the environment, no redirects."""
    return httpx.Client(base_url=base_url, timeout=timeout(kind), headers=headers, trust_env=False,
                        follow_redirects=False, **more)


def async_client(base_url="", kind="normal", headers=None, **more) -> httpx.AsyncClient:
    """A client for an async route. Same rules as client()."""
    return httpx.AsyncClient(base_url=base_url, timeout=timeout(kind), headers=headers, trust_env=False,
                             follow_redirects=False, **more)


# The failures worth another try: the neighbour restarted, or the answer did not start. A 4xx or a
# 5xx that arrived is an answer and is returned, never retried.
TRANSIENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.WriteTimeout,
             httpx.PoolTimeout, httpx.RemoteProtocolError)


def delay(attempt, base=0.15, cap=2.0) -> float:
    """Exponential, capped, with jitter: five services must not return in the same millisecond."""
    return min(cap, base * (2 ** attempt)) * (0.5 + random.random() / 2)


def retry(call, attempts=3, base=0.15, cap=2.0):
    """Runs a *safe* call again after a transient failure. Synchronous; use retry_async in a route.

    Only for idempotent calls (a GET, a probe, a scroll). Nothing in this stack retries a POST that
    writes, because the write may have landed before the connection broke.
    """
    for attempt in range(attempts):
        try:
            return call()
        except TRANSIENT:
            if attempt == attempts - 1:
                raise
            time.sleep(delay(attempt, base, cap))
    return call()                       # unreachable: the loop raises on the last attempt


async def retry_async(call, attempts=3, base=0.15, cap=2.0):
    """retry() for an async route: awaits between attempts instead of blocking the loop."""
    for attempt in range(attempts):
        try:
            return await call()
        except TRANSIENT:
            if attempt == attempts - 1:
                raise
            await asyncio.sleep(delay(attempt, base, cap))
    return await call()                 # unreachable: the loop raises on the last attempt
