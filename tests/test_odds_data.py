import httpx
import pytest

import src.data.odds as odds
from src.core.resilience import CircuitBreaker, redact_url


GOOD_EVENTS = [{
    "id": "evt1", "home_team": "Buffalo Bills", "away_team": "Kansas City Chiefs",
    "bookmakers": [{"key": "fanduel", "markets": [
        {"key": "h2h", "outcomes": [
            {"name": "Buffalo Bills", "price": -150},
            {"name": "Kansas City Chiefs", "price": 130},
        ]},
    ]}],
}]


class _FakeResponse:
    def __init__(self, json_data):
        self._json = json_data

    def raise_for_status(self):
        return None

    def json(self):
        return self._json


class _FakeClient:
    def __init__(self, results):
        self._results = list(results)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, *args, **kwargs):
        item = self._results.pop(0)
        if isinstance(item, Exception):
            raise item
        return _FakeResponse(item)


@pytest.fixture(autouse=True)
def isolate_breaker_and_caches(monkeypatch):
    monkeypatch.setattr(odds, "odds_circuit_breaker", CircuitBreaker("odds_test", 3, 60))
    monkeypatch.setattr(odds, "espn_circuit_breaker", CircuitBreaker("espn_test", 5, 60))
    for cache in (odds._espn_odds_cache, odds._odds_api_cache, odds._events_cache, odds._props_cache):
        cache._fresh.clear()
        cache._last_known.clear()
    monkeypatch.setattr(odds.settings, "odds_api_key", "test-key-12345")


async def test_fetch_game_odds_returns_none_without_api_key(monkeypatch):
    monkeypatch.setattr(odds.settings, "odds_api_key", None)
    result = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl")
    assert result is None


async def test_fetch_game_odds_succeeds_then_falls_back_to_stale_on_failure(monkeypatch):
    monkeypatch.setattr(odds.httpx, "AsyncClient", lambda **kw: _FakeClient([GOOD_EVENTS]))
    first = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl")
    assert first is not None
    assert first["is_stale"] is False
    assert first["home_ml_odds"] == -150

    odds._odds_api_cache._fresh.clear()
    odds._league_odds_cache._fresh.clear()  # bulk league payload tier also expires
    monkeypatch.setattr(
        odds.httpx, "AsyncClient",
        lambda **kw: _FakeClient([httpx.ConnectError("down")] * 10),
    )
    second = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl")
    assert second is not None
    assert second["is_stale"] is True
    assert second["home_ml_odds"] == -150


async def test_fetch_game_odds_rejects_malformed_payload(monkeypatch):
    monkeypatch.setattr(odds.httpx, "AsyncClient", lambda **kw: _FakeClient([{"not": "a list"}]))
    result = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl")
    assert result is None  # no prior stale value cached, fetch_game_odds swallows and returns None


async def test_fetch_game_odds_never_retries_4xx(monkeypatch):
    request = httpx.Request("GET", "https://example.com")
    response = httpx.Response(401, request=request)
    error = httpx.HTTPStatusError("unauthorized", request=request, response=response)

    calls = {"n": 0}

    class _CountingClient(_FakeClient):
        async def get(self, *args, **kwargs):
            calls["n"] += 1
            raise error

    monkeypatch.setattr(odds.httpx, "AsyncClient", lambda **kw: _CountingClient([]))
    result = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl")
    assert result is None
    assert calls["n"] == 1


def test_redact_url_hides_odds_api_key():
    url = f"{odds.settings.odds_api_base_url}/sports/x/odds?apiKey=test-key-12345&regions=us"
    assert "test-key-12345" not in redact_url(url)


async def test_fetch_game_odds_cache_only_never_goes_upstream(monkeypatch):
    """WR-01: cache_only returns a fresh matchup cache hit or None, with no Odds API request,
    and never the last-known-good copy."""
    def no_client(**kw):
        raise AssertionError("cache_only must not call the Odds API")

    monkeypatch.setattr(odds.httpx, "AsyncClient", no_client)
    assert await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl", cache_only=True) is None

    monkeypatch.setattr(odds.httpx, "AsyncClient", lambda **kw: _FakeClient([GOOD_EVENTS]))
    first = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl", force_refresh=True)
    monkeypatch.setattr(odds.httpx, "AsyncClient", no_client)
    hit = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl", cache_only=True)
    assert hit == first and hit["is_stale"] is False

    odds._odds_api_cache._fresh.clear()  # only the last-known-good copy remains
    assert await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl", cache_only=True) is None
