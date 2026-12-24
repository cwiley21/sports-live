import httpx
import pytest
from datetime import datetime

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
    first = await features.fetch_team_form("10", "nba", limit=5)
    assert first["is_stale"] is False
    assert first["last5"] == "1-0"

    features._form_cache.clear()  # force a re-fetch instead of the fast-path cache hit
    monkeypatch.setattr(
        features.httpx, "AsyncClient",
        lambda **kw: _FakeClient([httpx.ConnectError("down")] * 10),
    )
    second = await features.fetch_team_form("10", "nba", limit=5)
    assert second["is_stale"] is True
    assert second["last5"] == "1-0"  # last-known-good, not the empty placeholder


async def test_fetch_team_form_cold_start_falls_back_to_empty(monkeypatch):
    monkeypatch.setattr(
        features.httpx, "AsyncClient",
        lambda **kw: _FakeClient([httpx.ConnectError("down")] * 10),
    )
    result = await features.fetch_team_form("999", "nba", limit=5)
    assert result["last5"] == "N/A"
    assert "is_stale" not in result  # _empty_form() placeholder, not a stale-flagged value


async def test_fetch_team_form_rejects_malformed_payload(monkeypatch):
    monkeypatch.setattr(features.httpx, "AsyncClient", lambda **kw: _FakeClient([{"events": "nope"}]))
    result = await features.fetch_team_form("10", "nba", limit=5)
    assert result["last5"] == "N/A"  # validation failure -> no prior cache -> empty placeholder


# --- NFL advice form and roster come from the DB, never ESPN (Phase 30-10) -----------------------

@pytest.fixture
def nfl_no_espn(monkeypatch):
    calls = []

    async def recorder(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError("ESPN must not be called for NFL")

    monkeypatch.setattr(features.espn_transport, "get_json", recorder)
    monkeypatch.setattr(features.httpx, "AsyncClient", lambda **kw: calls.append("client"))
    return calls


def _seed_kc(db):
    from src.models import NflverseGame
    db.add_all([
        NflverseGame(game_id="2024_01_KC", season=2024, season_type="REG", week=1,
                     gameday=datetime(2024, 9, 8), home_team="KC", away_team="DEN",
                     home_score=27, away_score=20),
        NflverseGame(game_id="2024_02_KC", season=2024, season_type="REG", week=2,
                     gameday=datetime(2024, 9, 15), home_team="CIN", away_team="KC",
                     home_score=30, away_score=17),
    ])
    db.commit()


async def test_nfl_form_comes_from_db_without_espn(pg_session, pg_db_engine, monkeypatch, nfl_no_espn):
    from sqlalchemy.orm import sessionmaker
    from src.core import database
    _seed_kc(pg_session)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=pg_db_engine))
    result = await features.fetch_team_form("12", "nfl", limit=5)  # 12 = KC
    assert result["last5"] == "1-1"
    calls = nfl_no_espn
    assert calls == []
    assert features._form_cache["nfl:12:5"] == result  # cached


async def test_nfl_form_cache_is_used(monkeypatch, nfl_no_espn):
    features._form_cache["nfl:12:5"] = {"last5": "cached"}
    assert (await features.fetch_team_form("12", "nfl", limit=5))["last5"] == "cached"
    calls = nfl_no_espn
    assert calls == []


async def test_nfl_form_unknown_team_id_is_empty(nfl_no_espn):
    result = await features.fetch_team_form("99999", "nfl", limit=5)
    assert result["last5"] == "N/A"
    calls = nfl_no_espn
    assert calls == []


async def test_nfl_roster_summary_is_empty_without_espn(nfl_no_espn):
    result = await features.fetch_team_roster_summary("12", "nfl")
    assert result["key_players"] == [] and result["team_id"] == "12"
    calls = nfl_no_espn
    assert calls == []


async def test_nba_roster_still_reaches_the_transport(monkeypatch):
    seen = []

    async def recorder(url, **kw):
        seen.append(url)
        return {"athletes": []}

    monkeypatch.setattr(features.espn_transport, "get_json", recorder)
    await features.fetch_team_roster_summary("5", "nba")
    assert len(seen) == 1 and "basketball/nba" in seen[0]
