import httpx
import pytest

import src.data.nfl as nfl
import src.data.nba as nba
from src.core.resilience import CircuitBreaker


class _FakeResponse:
    def __init__(self, json_data):
        self._json = json_data

    def raise_for_status(self):
        return None

    def json(self):
        return self._json


class _FakeClient:
    """Each call to .get() pops the next canned result (a dict payload or an Exception)."""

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


SCOREBOARD_OK = {"events": [{"id": "1", "competitions": [{"competitors": [
    {"team": {"id": "10", "displayName": "Home", "abbreviation": "HOM"}, "homeAway": "home", "score": "10"},
    {"team": {"id": "20", "displayName": "Away", "abbreviation": "AWY"}, "homeAway": "away", "score": "7"},
]}], "status": {"type": {"state": "pre"}}}]}


@pytest.fixture(autouse=True)
def isolate_breaker_and_caches(monkeypatch):
    """Fresh circuit breaker + cleared caches per test so failures/state don't leak across tests."""
    for mod in (nfl, nba):
        monkeypatch.setattr(mod, "espn_circuit_breaker", CircuitBreaker("espn_test", 5, 60))
        mod._scoreboard_cache._fresh.clear()
        mod._scoreboard_cache._last_known.clear()
        mod._live_summary_cache._fresh.clear()
        mod._live_summary_cache._last_known.clear()
        mod._pregame_summary_cache._fresh.clear()
        mod._pregame_summary_cache._last_known.clear()


@pytest.mark.parametrize("mod", [nfl, nba])
async def test_get_scoreboard_falls_back_to_stale_after_failure(monkeypatch, mod):
    monkeypatch.setattr(mod.httpx, "AsyncClient", lambda **kw: _FakeClient([SCOREBOARD_OK]))
    first = await mod.get_scoreboard()
    assert first["is_stale"] is False
    assert len(first["games"]) == 1

    # Force cache expiry so the next call actually fetches again.
    mod._scoreboard_cache._fresh.clear()
    from src.data.scoreboards import raw_scoreboards  # shared league payload tier also expires
    raw_scoreboards._fresh.clear()
    monkeypatch.setattr(
        mod.httpx, "AsyncClient",
        lambda **kw: _FakeClient([httpx.ConnectError("down")] * 10),
    )
    second = await mod.get_scoreboard()
    assert second["is_stale"] is True
    assert len(second["games"]) == 1


@pytest.mark.parametrize("mod", [nfl, nba])
async def test_get_scoreboard_raises_when_no_prior_cache_and_upstream_down(monkeypatch, mod):
    monkeypatch.setattr(
        mod.httpx, "AsyncClient",
        lambda **kw: _FakeClient([httpx.ConnectError("down")] * 10),
    )
    with pytest.raises(httpx.ConnectError):
        await mod.get_scoreboard()


@pytest.mark.parametrize("mod", [nfl, nba])
async def test_get_scoreboard_rejects_malformed_payload(monkeypatch, mod):
    monkeypatch.setattr(mod.httpx, "AsyncClient", lambda **kw: _FakeClient([{"events": "not-a-list"}]))
    with pytest.raises(Exception):
        await mod.get_scoreboard()


@pytest.mark.parametrize("mod", [nfl, nba])
async def test_get_scoreboard_never_retries_4xx(monkeypatch, mod):
    request = httpx.Request("GET", "https://example.com")
    response = httpx.Response(404, request=request)
    error = httpx.HTTPStatusError("not found", request=request, response=response)

    calls = {"n": 0}

    class _CountingClient(_FakeClient):
        async def get(self, *args, **kwargs):
            calls["n"] += 1
            raise error

    monkeypatch.setattr(mod.httpx, "AsyncClient", lambda **kw: _CountingClient([]))
    with pytest.raises(httpx.HTTPStatusError):
        await mod.get_scoreboard()
    assert calls["n"] == 1


SUMMARY_OK = {"header": {"competitions": [{"status": {"type": {"state": "pre"}}, "competitors": []}]}}


@pytest.mark.parametrize("mod", [nfl, nba])
async def test_get_game_summary_require_fresh_raises_instead_of_falling_back(monkeypatch, mod):
    # Seed a prior successful fetch so a stale value WOULD be available.
    monkeypatch.setattr(mod.httpx, "AsyncClient", lambda **kw: _FakeClient([SUMMARY_OK]))
    await mod.get_game_summary("123")

    monkeypatch.setattr(
        mod.httpx, "AsyncClient",
        lambda **kw: _FakeClient([httpx.ConnectError("down")] * 10),
    )
    with pytest.raises(httpx.ConnectError):
        await mod.get_game_summary("123", require_fresh=True)
