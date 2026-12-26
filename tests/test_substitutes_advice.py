"""NFL advice never refreshes odds through ESPN; NBA and MLB still do (Phase 30-10)."""
import asyncio
from datetime import datetime

import pytest

import main
from src.models import GameOdds


@pytest.fixture
def calls(monkeypatch):
    """Recorders for every ESPN-backed odds reader; they append to `calls` and then fail."""
    seen = []

    async def refresh(game_id, sport, db, *, explicit=True):
        seen.append(("refresh", sport))
        raise RuntimeError("refresh unavailable")

    async def summary(game_id):
        seen.append(("summary", game_id))
        raise RuntimeError("ESPN must not be called")

    async def fetch_odds(*a, **k):
        seen.append(("odds_api", a))
        return None

    async def form(team_id, sport):
        return {}

    async def roster(team_id, sport):
        return {}

    monkeypatch.setattr(main, "_refresh_game_odds", refresh)
    monkeypatch.setattr(main.odds_data, "fetch_game_odds", fetch_odds)
    monkeypatch.setattr(main, "fetch_team_form", form)
    monkeypatch.setattr(main, "fetch_team_roster_summary", roster)
    monkeypatch.setattr(main, "get_advice", lambda payload, base_url, model: "analysis")
    monkeypatch.setattr(main._source_for("nfl"), "get_game_summary", summary, raising=False)
    return seen


async def _game(game_id):
    return {"id": game_id, "homeTeam": {"id": "1", "abbreviation": "HOM"},
            "awayTeam": {"id": "2", "abbreviation": "AWY"}}


def _advice(db, game_id, sport):
    body = main.AdviceRequest(prediction_type="moneyline", pick="HOM")
    return asyncio.run(main._get_advice_for_game(game_id, sport, body, _game, db))


def _seed_stale(db, game_id, sport):
    db.add(GameOdds(game_id=game_id, sport=sport, home_ml_odds=-150, away_ml_odds=130,
                    fetched_at=datetime(2000, 1, 1)))
    db.commit()


def test_nfl_advice_with_stale_row_makes_no_espn_call(pg_session, calls):
    _seed_stale(pg_session, "nfl-stale", "nfl")
    resp = _advice(pg_session, "nfl-stale", "nfl")
    assert resp.advice == "analysis"
    assert calls == []


def test_nfl_advice_with_missing_row_runs_without_odds(pg_session, calls):
    resp = _advice(pg_session, "nfl-missing", "nfl")
    assert resp.advice == "analysis"
    assert calls == []


def test_nba_advice_with_stale_row_makes_no_odds_or_espn_call(pg_session, calls):
    _seed_stale(pg_session, "nba-stale", "nba")
    resp = _advice(pg_session, "nba-stale", "nba")
    assert resp.advice == "analysis"
    assert calls == []
    assert resp.data_status["odds_stale"] is True
