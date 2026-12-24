"""CHAIN-02: refusal-aware circuit breaker, gated on the live_fallback_enabled kill switch."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from src.config import settings
from src.config.settings import Settings
from src.core import resilience
from src.core.resilience import CircuitBreaker, CircuitBreakerOpenError, RetryPolicy, retry_with_backoff

POLICY = RetryPolicy(max_retries=0, base_delay=0.0, timeout=1.0)


def _status_error(code):
    req = httpx.Request("GET", "https://example.invalid/x")
    return httpx.HTTPStatusError("boom", request=req, response=httpx.Response(code, request=req))


class Counter:
    def __init__(self, code=403):
        self.calls = 0
        self.code = code

    async def __call__(self):
        self.calls += 1
        raise _status_error(self.code)


async def _run(fn, breaker):
    try:
        await retry_with_backoff(fn, POLICY, breaker=breaker, source="espn")
    except (httpx.HTTPStatusError, CircuitBreakerOpenError):
        pass


def test_default_pins():
    assert Settings.model_fields["live_fallback_enabled"].default is False
    assert Settings.model_fields["espn_refusal_cooldown_seconds"].default == 900


def test_refusal_cooldown_validator_bounds():
    with pytest.raises(ValueError):
        Settings(espn_refusal_cooldown_seconds=10)
    with pytest.raises(ValueError):
        Settings(espn_refusal_cooldown_seconds=10**7)


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [403, 401])
async def test_switch_on_first_refusal_trips(monkeypatch, code):
    monkeypatch.setattr(settings, "live_fallback_enabled", True)
    br = CircuitBreaker("route_x", 5, 60, refusal_cooldown_seconds=900)
    fn = Counter(code)
    for _ in range(3):
        await _run(fn, br)
    assert br.is_open()
    assert fn.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [429, 404])
async def test_switch_on_other_4xx_not_refusal(monkeypatch, code):
    monkeypatch.setattr(settings, "live_fallback_enabled", True)
    br = CircuitBreaker("route_x", 5, 60, refusal_cooldown_seconds=900)
    await _run(Counter(code), br)
    assert not br.is_open()
    assert br._failures == 1


@pytest.mark.asyncio
async def test_cooldown_longer_than_default(monkeypatch):
    monkeypatch.setattr(settings, "live_fallback_enabled", True)
    br = CircuitBreaker("route_x", 5, 60, refusal_cooldown_seconds=900)
    await _run(Counter(), br)
    br._tripped_at = datetime.now(timezone.utc) - timedelta(seconds=61)
    assert br.is_open()
    br._tripped_at = datetime.now(timezone.utc) - timedelta(seconds=901)
    assert not br.is_open()
    assert br._trip_cooldown == br.cooldown


@pytest.mark.asyncio
async def test_reset_on_success_restores_default_cooldown(monkeypatch):
    monkeypatch.setattr(settings, "live_fallback_enabled", True)
    br = CircuitBreaker("route_x", 5, 60, refusal_cooldown_seconds=900)
    await _run(Counter(), br)
    br.record_success()
    assert not br.is_open()
    assert br._trip_cooldown == br.cooldown


@pytest.mark.asyncio
async def test_shared_breaker_intentional(monkeypatch):
    """The refusal cooldown on the shared ESPN breaker also pauses odds/features/standings calls."""
    shared = resilience.espn_circuit_breaker
    shared.record_success()
    try:
        monkeypatch.setattr(settings, "live_fallback_enabled", True)
        await _run(Counter(), shared)
        other = Counter(200)
        await _run(other, shared)
        assert other.calls == 0
        assert shared.is_open()

        shared.record_success()
        monkeypatch.setattr(settings, "live_fallback_enabled", False)
        await _run(Counter(), shared)
        assert not shared.is_open()
    finally:
        shared.record_success()


@pytest.mark.asyncio
async def test_switch_off_is_todays_behavior(monkeypatch):
    assert settings.live_fallback_enabled is False
    br = CircuitBreaker("route_x", 5, 60, refusal_cooldown_seconds=900)
    fn = Counter(403)
    await _run(fn, br)
    assert br._failures == 1 and not br.is_open()
    for _ in range(4):
        await _run(fn, br)
    assert br.is_open()
    assert br._trip_cooldown == timedelta(seconds=60)
