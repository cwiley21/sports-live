import httpx
import pytest

import src.data.features as features
from src.core.resilience import CircuitBreaker


SCHEDULE_OK = {"events": [
    {"competitions": [{"status": {"type": {"state": "post"}}, "competitors": [
        {"team": {"id": "10"}, "score": 24, "winner": True},
        {"team": {"id": "20"}, "score": 17, "winner": False},
    ]}]},
]}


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
    monkeypatch.setattr(features, "espn_circuit_breaker", CircuitBreaker("espn_test", 5, 60))
    features._form_cache.clear()
    features._roster_cache.clear()
    features._form_last_known._fresh.clear()
    features._form_last_known._last_known.clear()
    features._roster_last_known._fresh.clear()
    features._roster_last_known._last_known.clear()


async def test_fetch_team_form_success_then_stale_fallback_on_failure(monkeypatch):
    monkeypatch.setattr(features.httpx, "AsyncClient", lambda **kw: _FakeClient([SCHEDULE_OK]))
    first = await features.fetch_team_form("10", "nfl", limit=5)
    assert first["is_stale"] is False
    assert first["last5"] == "1-0"

    features._form_cache.clear()  # force a re-fetch instead of the fast-path cache hit
    monkeypatch.setattr(
        features.httpx, "AsyncClient",
        lambda **kw: _FakeClient([httpx.ConnectError("down")] * 10),
    )
    second = await features.fetch_team_form("10", "nfl", limit=5)
    assert second["is_stale"] is True
    assert second["last5"] == "1-0"  # last-known-good, not the empty placeholder


async def test_fetch_team_form_cold_start_falls_back_to_empty(monkeypatch):
    monkeypatch.setattr(
        features.httpx, "AsyncClient",
        lambda **kw: _FakeClient([httpx.ConnectError("down")] * 10),
    )
    result = await features.fetch_team_form("999", "nfl", limit=5)
    assert result["last5"] == "N/A"
    assert "is_stale" not in result  # _empty_form() placeholder, not a stale-flagged value


async def test_fetch_team_form_rejects_malformed_payload(monkeypatch):
    monkeypatch.setattr(features.httpx, "AsyncClient", lambda **kw: _FakeClient([{"events": "nope"}]))
    result = await features.fetch_team_form("10", "nfl", limit=5)
    assert result["last5"] == "N/A"  # validation failure -> no prior cache -> empty placeholder
