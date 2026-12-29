"""B11: a session's standing context is compiled once per write version, and never goes stale."""
import asyncio

import pytest

from conftest import wait_for
from memory.context import ContextCache, write_version


def test_the_cache_reuses_a_version_and_recompiles_after_a_write():
    cache, built = ContextCache(), []

    def build():
        built.append(1)
        return ["the last message"]

    first, reused = cache.compiled("s1", 7, build)
    second, reused_again = cache.compiled("s1", 7, build)
    assert first is second and reused is False and reused_again is True and len(built) == 1
    third, reused_after_write = cache.compiled("s1", 8, build)
    assert reused_after_write is False and len(built) == 2 and third == first
    assert len(cache) == 1                    # the older version of this session is dropped
    assert (cache.computed, cache.reused) == (2, 1)


def test_the_cache_is_bounded_and_can_be_invalidated():
    cache = ContextCache(limit=3)
    for n in range(6):
        cache.compiled(f"s{n}", 1, lambda n=n: [n])
    assert len(cache) == 3 and [k[0] for k in cache._items] == ["s3", "s4", "s5"]
    cache.invalidate("s4")
    assert "s4" not in [k[0] for k in cache._items]
    cache.compiled("s9", 1, lambda: [9])
    cache.invalidate()
    assert len(cache) == 0


def test_a_turn_reuses_the_compiled_principles_until_the_memory_changes(stack):
    """End to end: same principles, same bytes, no search; save an idea and it compiles again."""
    stack.mem("POST", "principles", {"statement": "Keep it simple", "kind": "principle", "domain": "mixed"})
    token = stack.http.headers["Authorization"].removeprefix("Bearer ")
    budget = {"principles": 300, "memory": 600, "recent": 800}

    def turn(text, session=None):
        return stack.http.post(f"{stack.memory.url}/internal/v1/turn", json={
            "token": token, "text": text, "device": "laptop", "budget": budget,
            **({"session_id": session} if session else {})}).json()

    first = turn("the invoice app")
    assert first["compiled"] is False and first["version"] >= 0
    assert [p["text"] for p in first["principles"]] == ["Keep it simple"]
    second = turn("and the bakery now", first["session_id"])
    assert second["compiled"] is True and second["version"] == first["version"]
    assert second["principles"] == first["principles"]      # identical bytes, so the prefill is reused

    stack.mem("POST", "principles", {"statement": "Show the month first", "kind": "principle", "domain": "mixed"})
    third = turn("which screen first?", first["session_id"])
    assert third["compiled"] is False and third["version"] > first["version"]
    assert {p["text"] for p in third["principles"]} == {"Keep it simple", "Show the month first"}
