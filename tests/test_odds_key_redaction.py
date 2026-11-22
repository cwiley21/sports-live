"""The Odds API key must never reach a log line, a raised exception message or an HTTP error body."""
import asyncio
import contextlib
import logging

import httpx
import pytest

import src.core.resilience as resilience
import src.data.odds as odds
from src.core.resilience import CircuitBreaker

KEY = "k3y-SHOULD-never-leak-7731"


def _install_transport(monkeypatch, status):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(status, json={"message": "nope"}, request=request)

    @contextlib.asynccontextmanager
    async def fake_client(*, timeout=5.0, provider="espn"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            yield client

    monkeypatch.setattr(odds, "upstream_client", fake_client)
    return calls


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(odds.settings, "odds_api_key", KEY)
    monkeypatch.setattr(odds, "odds_circuit_breaker", CircuitBreaker("odds_test", 50, 60))

    async def no_sleep(_):
        return None

    monkeypatch.setattr(resilience.asyncio, "sleep", no_sleep)


def _chain_text(exc):
    parts, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        parts.append(f"{exc!s}|{exc!r}")
        if isinstance(exc, httpx.HTTPStatusError):
            parts.append(str(exc.request.url))
            parts.append(str(exc.response.request.url))
        exc = exc.__cause__ or exc.__context__
    return "\n".join(parts)


def _logged(caplog):
    out = []
    for r in caplog.records:
        out.append(r.getMessage())
        if r.exc_info:
            out.append(_chain_text(r.exc_info[1]))
    return "\n".join(out)


@pytest.mark.parametrize("status", [401, 422, 500])
def test_forced_refresh_failure_hides_key(monkeypatch, caplog, status):
    calls = _install_transport(monkeypatch, status)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(httpx.HTTPStatusError) as info:
        asyncio.run(odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl", force_refresh=True))
    assert calls and KEY in calls[0]  # the real request did carry the key
    assert info.value.response.status_code == status  # classification data preserved
    assert KEY not in _chain_text(info.value)
    assert KEY not in _logged(caplog)


@pytest.mark.parametrize("status", [401, 500])
def test_all_odds_paths_hide_key(monkeypatch, caplog, status):
    _install_transport(monkeypatch, status)
    caplog.set_level(logging.DEBUG)
    asyncio.run(odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl"))
    asyncio.run(odds._fetch_events("nfl"))
    asyncio.run(odds._fetch_event_props("evt1", "nfl"))
    assert caplog.records
    assert KEY not in _logged(caplog)


def test_retry_classification_unchanged(monkeypatch):
    for status, expected_calls in ((401, 1), (500, 2)):
        monkeypatch.setattr(odds, "odds_circuit_breaker", CircuitBreaker("odds_test", 50, 60))
        calls = _install_transport(monkeypatch, status)
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(odds.fetch_game_odds("A", "B", "nfl", force_refresh=True))
        assert len(calls) == expected_calls  # odds_retry_max_attempts_live == 1


def test_retry_log_redacts_raw_exception(caplog):
    request = httpx.Request("GET", f"https://x.test/odds?apiKey={KEY}")
    response = httpx.Response(500, request=request)

    async def boom():
        raise httpx.HTTPStatusError(f"Server error for url {request.url}", request=request, response=response)

    caplog.set_level(logging.DEBUG)
    policy = resilience.RetryPolicy(max_retries=1, base_delay=0, timeout=1)
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(resilience.retry_with_backoff(boom, policy, source="odds_api"))
    assert KEY not in _logged(caplog)


def test_general_exception_handler_redacts_key():
    import main

    exc = RuntimeError(f"failed https://api.the-odds-api.com/v4/x?apiKey={KEY}&regions=us")
    response = asyncio.run(main.general_exception_handler(None, exc))
    assert KEY not in response.body.decode()
