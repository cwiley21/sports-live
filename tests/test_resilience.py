import httpx
import pytest

from src.core.resilience import (
    CircuitBreaker,
    CircuitBreakerOpenError,
    FreshOrStaleCache,
    RetryPolicy,
    redact_url,
    retry_with_backoff,
)


def test_redact_url_masks_api_key():
    url = "https://api.the-odds-api.com/v4/sports/foo/odds?apiKey=supersecret123&regions=us"
    redacted = redact_url(url)
    assert "supersecret123" not in redacted
    assert "apiKey=***" in redacted


def test_circuit_breaker_opens_after_threshold_and_resets_after_cooldown():
    breaker = CircuitBreaker("test", failure_threshold=3, cooldown_seconds=60)
    breaker.record_failure()
    breaker.record_failure()
    assert breaker.is_open() is False
    breaker.record_failure()
    assert breaker.is_open() is True
    # Simulate the cooldown window having elapsed.
    breaker._tripped_at = breaker._tripped_at.replace(year=2000)
    assert breaker.is_open() is False
    assert breaker._failures == 0


def test_circuit_breaker_record_success_resets_failure_count():
    breaker = CircuitBreaker("test", failure_threshold=2, cooldown_seconds=60)
    breaker.record_failure()
    breaker.record_success()
    breaker.record_failure()
    assert breaker.is_open() is False  # only 1 consecutive failure since the reset


async def test_retry_with_backoff_retries_transient_then_succeeds():
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ConnectError("boom")
        return "ok"

    policy = RetryPolicy(max_retries=2, base_delay=0.01, timeout=1.0)
    result = await retry_with_backoff(flaky, policy, source="test")
    assert result == "ok"
    assert calls["n"] == 3


async def test_retry_with_backoff_never_retries_4xx():
    calls = {"n": 0}
    request = httpx.Request("GET", "https://example.com")
    response = httpx.Response(400, request=request)

    async def bad_request():
        calls["n"] += 1
        raise httpx.HTTPStatusError("bad", request=request, response=response)

    policy = RetryPolicy(max_retries=3, base_delay=0.01, timeout=1.0)
    with pytest.raises(httpx.HTTPStatusError):
        await retry_with_backoff(bad_request, policy, source="test")
    assert calls["n"] == 1


async def test_retry_with_backoff_exhausts_retries_on_5xx_then_raises_and_trips_breaker():
    request = httpx.Request("GET", "https://example.com")
    response = httpx.Response(503, request=request)
    breaker = CircuitBreaker("test5xx", failure_threshold=1, cooldown_seconds=60)

    async def always_503():
        raise httpx.HTTPStatusError("down", request=request, response=response)

    policy = RetryPolicy(max_retries=1, base_delay=0.01, timeout=1.0)
    with pytest.raises(httpx.HTTPStatusError):
        await retry_with_backoff(always_503, policy, breaker=breaker, source="test5xx")
    assert breaker.is_open() is True


async def test_retry_with_backoff_raises_circuit_breaker_open_without_calling_fn():
    breaker = CircuitBreaker("test2", failure_threshold=1, cooldown_seconds=60)
    breaker.record_failure()
    assert breaker.is_open() is True

    calls = {"n": 0}

    async def never_called():
        calls["n"] += 1
        return "unreachable"

    policy = RetryPolicy(max_retries=2, base_delay=0.01, timeout=1.0)
    with pytest.raises(CircuitBreakerOpenError):
        await retry_with_backoff(never_called, policy, breaker=breaker, source="test2")
    assert calls["n"] == 0


def test_fresh_or_stale_cache_fresh_then_stale_after_expiry():
    cache = FreshOrStaleCache(ttl_seconds=0)  # treat every entry as immediately expired
    cache.store("k", {"value": 1})
    assert cache.get_fresh("k") is None
    stale = cache.get_stale("k")
    assert stale["value"] == 1
    assert stale["is_stale"] is True


def test_fresh_or_stale_cache_returns_none_when_never_stored():
    cache = FreshOrStaleCache(ttl_seconds=60)
    assert cache.get_fresh("missing") is None
    assert cache.get_stale("missing") is None
