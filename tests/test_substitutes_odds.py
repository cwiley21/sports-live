"""Plan 30-05: GET odds routes serve the stored Odds API row first (X-Live-Source: db)."""
from datetime import datetime, timedelta

import httpx
import pytest

import main
from src.models import GameOdds

from tests.test_mlb_picks import ESPN_ODDS, env  # noqa: F401

# NBA stays on ESPN (D-30R-2): only NFL and MLB GET odds read the stored row first.
ROUTES = [("nfl", ""), ("mlb", "/mlb")]


def _seed(Session, sport="nfl", gid="g1", age=timedelta(minutes=5), **kw):
    db = Session()
    vals = dict(home_ml_odds=-200, away_ml_odds=170, spread=-4.5, spread_odds=-110,
                spread_away_odds=-110, total=44.5, over_odds=-108, under_odds=-112, source="the-odds-api")
    vals.update(kw)
    db.add(GameOdds(game_id=gid, sport=sport, fetched_at=datetime.utcnow() - age, **vals))
    db.commit()
    db.close()


@pytest.fixture
def espn_calls(monkeypatch):
    calls = []

    async def fake(game_id, sport, **kw):
        calls.append((sport, game_id))
        return ESPN_ODDS.get((sport, game_id))

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", fake)
    return calls


@pytest.mark.parametrize("flag", [True, False])
def test_odds_from_db_when_espn_403(env, monkeypatch, flag):
    client, Session, _ = env
    monkeypatch.setattr(main.settings, "live_fallback_enabled", flag, raising=False)

    async def boom(*a, **k):
        raise RuntimeError("403")

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", boom)
    _seed(Session)
    r = client.get("/games/g1/odds")
    assert r.status_code == 200
    assert r.json()["home_ml_odds"] == -200


def test_db_row_preferred(env, espn_calls):
    client, Session, _ = env
    _seed(Session)
    ESPN_ODDS[("nfl", "g1")] = {"home_ml_odds": -999}
    r = client.get("/games/g1/odds")
    assert r.json()["home_ml_odds"] == -200
    assert espn_calls == []


def test_no_row_falls_back(env, espn_calls):
    client, _, _ = env
    ESPN_ODDS[("nfl", "g1")] = {"home_ml_odds": -120, "source": "espn"}
    r = client.get("/games/g1/odds")
    assert r.status_code == 200 and r.json()["home_ml_odds"] == -120
    assert "x-live-source" not in r.headers


def test_no_row_espn_none_404(env, espn_calls):
    client, _, _ = env
    assert client.get("/games/g1/odds").status_code == 404


def test_no_row_espn_down_503(env, monkeypatch):
    client, _, _ = env

    async def boom(*a, **k):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", boom)
    r = client.get("/games/g1/odds")
    assert r.status_code == 503


def test_fetched_at_tz(env, espn_calls):
    client, Session, _ = env
    _seed(Session)
    assert client.get("/games/g1/odds").json()["fetched_at"].endswith("+00:00")


@pytest.mark.parametrize("sport,prefix", ROUTES)
def test_db_header_source(env, espn_calls, sport, prefix):
    client, Session, _ = env
    _seed(Session, sport=sport)
    r = client.get(f"{prefix}/games/g1/odds")
    assert r.status_code == 200
    assert r.headers["x-live-source"] == "db"
    assert r.headers["x-live-freshness"] == "fresh"


def test_old_row_still_served_on_page(env, espn_calls):
    client, Session, _ = env
    _seed(Session, age=timedelta(hours=9))
    r = client.get("/games/g1/odds")
    assert r.status_code == 200
    assert r.json()["fetched_at"]
    assert r.headers["x-live-freshness"] == "stale"


def test_nba_get_ignores_stored_row(env, espn_calls):
    """D-30R-2: NBA GET odds reads ESPN as before Phase 30, even when a stored row exists."""
    client, Session, _ = env
    _seed(Session, sport="nba")
    ESPN_ODDS[("nba", "g1")] = {"home_ml_odds": -125, "source": "espn"}
    r = client.get("/nba/games/g1/odds")
    assert r.status_code == 200 and r.json()["home_ml_odds"] == -125
    assert espn_calls == [("nba", "g1")]
    assert "x-live-source" not in r.headers
