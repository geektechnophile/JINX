"""The ladder: a port with a weaker rung answers instead of failing, and says which rung spoke."""
import asyncio

import pytest

import jinx_ladder


def test_the_first_rung_that_answers_serves_the_call():
    async def strong():
        return "by meaning"

    async def weak():
        raise AssertionError("the weak rung must not run when the strong one answers")

    out = asyncio.run(jinx_ladder.Ladder("memory", [("meaning", strong), ("words", weak)]).call())
    assert out.value == "by meaning" and out.rung == "meaning" and not out.degraded and out.note == ""


def test_a_dead_rung_falls_to_the_next_and_the_fall_is_kept():
    async def strong():
        raise httpx_like()

    async def weak():
        return ["the note that says the word"]

    out = asyncio.run(jinx_ladder.Ladder("memory", [("meaning", strong), ("words", weak)]).call())
    assert out.value == ["the note that says the word"] and out.rung == "words"
    assert out.degraded and out.fell_from == ("meaning",)
    assert out.note == jinx_ladder.NOTE["memory"]
    assert jinx_ladder.headers(out) == {"x-ladder": "words", "x-degraded": "meaning"}


def test_every_rung_dead_raises_the_last_reason_not_a_generic_one():
    async def first():
        raise TimeoutError("qdrant did not answer")

    async def second():
        raise KeyError("the words index is missing too")

    with pytest.raises(KeyError, match="words index"):
        asyncio.run(jinx_ladder.Ladder("memory", [("meaning", first), ("words", second)]).call())


class httpx_like(Exception):
    """What a dead dependency looks like from here: any exception at all."""
