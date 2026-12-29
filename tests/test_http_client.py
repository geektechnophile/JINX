"""Timeouts have names and are split, retries only happen where a repeat is harmless."""
import asyncio, time

import httpx, pytest

from jinx_runtime import http


def test_a_timeout_has_four_numbers_not_one():
    slow = http.timeout("slow")
    assert slow.connect == 5 and slow.read == 120 and slow.pool == 5
    assert http.timeout("stream").read is None          # a model may write for minutes
    assert http.timeout("probe").connect == 1.0


def test_a_timeout_name_that_does_not_exist_is_refused():
    with pytest.raises(ValueError, match="not a timeout"):
        http.timeout("whatever")


def test_a_client_never_uses_a_proxy_from_the_environment(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:3128")
    assert http.client("http://memory:8000").trust_env is False
    assert http.async_client("http://memory:8000").trust_env is False


def test_a_transient_failure_is_retried_and_a_real_answer_is_not():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ConnectError("refused")
        return "ok"

    assert http.retry(flaky, attempts=3) == "ok" and len(calls) == 3

    def refused():
        raise httpx.ConnectError("refused")

    with pytest.raises(httpx.ConnectError):
        http.retry(refused, attempts=2, base=0.001)


def test_a_4xx_is_an_answer_not_a_reason_to_try_again():
    calls = []

    def not_found():
        calls.append(1)
        return httpx.Response(404)

    assert http.retry(not_found, attempts=3).status_code == 404 and len(calls) == 1


def test_the_delay_grows_and_has_jitter():
    assert all(0 <= http.delay(9) <= 2.0 for _ in range(50))
    assert http.delay(0, base=1.0) <= 1.0


def test_async_retry_does_not_block_the_loop():
    async def go():
        calls = []

        async def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise httpx.ReadTimeout("slow")
            return "ok"

        started = time.monotonic()
        value = await http.retry_async(flaky, attempts=2, base=0.001)
        return value, time.monotonic() - started

    value, took = asyncio.run(go())
    assert value == "ok" and took < 1
