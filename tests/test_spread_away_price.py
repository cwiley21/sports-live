"""An away-spread pick is priced at the away side's own spread price, not the home side's.

Real ESPN pickcenter data carries both (NFL fixture: home -3.5 at -102, away +3.5 at -118) and so
does The Odds API's `spreads` market. The shared `spread_odds` stays the home price; the new
`spread_away_odds` is the away price. When the away price is unknown, the shared value is used.
"""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

import main
import src.data.odds as odds
from src.core import parlay
from src.core.migrations import upgrade_to_head
from tests._pgdb import pg_engine
from src.core.resilience import CircuitBreaker
from src.models import GameOdds, ParlayLeg, Prediction

from tests.test_mlb_picks import ESPN_ODDS, _mlb_game, env  # noqa: F401
from tests.test_parlay_create import BASE_ODDS, leg, pe  # noqa: F401

FIXTURES = Path(__file__).parent / "fixtures"


# --- source payloads -------------------------------------------------------------------------

def test_espn_payload_has_separate_away_spread_price():
    data = json.loads((FIXTURES / "espn_nfl_summary_pre.json").read_text(encoding="utf-8"))
    normalized = odds._normalize_espn_odds(data["pickcenter"][0], "LAR", "SEA")
    assert normalized["spread_odds"] == -102  # home close price, unchanged
    assert normalized["spread_away_odds"] == -118


def test_espn_away_price_missing_is_none():
    item = {"spread": -3.5, "pointSpread": {"home": {"close": {"line": "-3.5", "odds": "-110"}}}}
    normalized = odds._normalize_espn_odds(item, "H", "A")
    assert normalized["spread_odds"] == -110
    assert normalized["spread_away_odds"] is None


def test_odds_api_away_spread_price(monkeypatch):
    monkeypatch.setattr(odds, "odds_circuit_breaker", CircuitBreaker("odds_away", 3, 60))
    monkeypatch.setattr(odds.settings, "odds_api_key", "test-key-12345")
    for cache in (odds._league_odds_cache, odds._odds_api_cache):
        cache._fresh.clear()
        cache._last_known.clear()
    event = {
        "id": "e1", "home_team": "Home Team", "away_team": "Away Team",
        "commence_time": "2030-01-01T00:00:00Z",
        "bookmakers": [{"key": "fd", "markets": [
            {"key": "spreads", "outcomes": [
                {"name": "Home Team", "price": 150, "point": -1.5},
                {"name": "Away Team", "price": -180, "point": 1.5}]},
        ]}],
    }

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return [event]

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            return _Resp()

    monkeypatch.setattr(odds.httpx, "AsyncClient", lambda **kw: _Client())
    result = asyncio.run(odds.fetch_game_odds("Home Team", "Away Team", "mlb"))
    assert result["spread"] == -1.5
    assert result["spread_odds"] == 150
    assert result["spread_away_odds"] == -180


# --- pricing helpers -------------------------------------------------------------------------

GAME = {"homeTeam": {"abbreviation": "HOM"}, "awayTeam": {"abbreviation": "AWY"}}


def _record(**kw):
    base = dict(home_ml_odds=-150, away_ml_odds=130, spread=-3.0, spread_odds=-102,
                spread_away_odds=-118, total=44.5, over_odds=-105, under_odds=-115)
    base.update(kw)
    return SimpleNamespace(**base)


def test_straight_multiplier_uses_each_sides_price():
    rec = _record()
    assert main._get_prediction_multiplier("spread", "HOM", GAME, rec) == main.american_to_payout_multiplier(-102)
    assert main._get_prediction_multiplier("spread", "AWY", GAME, rec) == main.american_to_payout_multiplier(-118)


def test_straight_multiplier_falls_back_when_away_price_missing():
    rec = _record(spread_away_odds=None)
    assert main._get_prediction_multiplier("spread", "AWY", GAME, rec) == main.american_to_payout_multiplier(-102)


def test_current_leg_price_uses_side_price():
    odds_dict = dict(spread=-3.0, spread_odds=-102, spread_away_odds=-118)
    assert parlay.current_leg_price(odds_dict, "HOM", "AWY", "spread", "HOM") == (-3.0, -102)
    assert parlay.current_leg_price(odds_dict, "HOM", "AWY", "spread", "AWY") == (-3.0, -118)
    legacy = dict(spread=-3.0, spread_odds=-102)
    assert parlay.current_leg_price(legacy, "HOM", "AWY", "spread", "AWY") == (-3.0, -102)
    assert parlay.current_leg_price({**odds_dict, "spread_away_odds": None},
                                    "HOM", "AWY", "spread", "AWY") == (-3.0, -102)


# --- routes ----------------------------------------------------------------------------------

def test_straight_away_spread_pick_charged_away_price_and_old_rows_unchanged(env):
    client, Session, games = env
    games[("mlb", "s1")] = _mlb_game("s1")  # STL home, CHC away
    games[("mlb", "s2")] = _mlb_game("s2")
    # The straight pick is priced from the same ESPN odds the slip shows, not a stored row.
    ESPN_ODDS[("mlb", "s1")] = dict(spread=1.5, spread_odds=-110, spread_away_odds=-130,
                                    total=8.5, over_odds=-105, under_odds=-115)
    ESPN_ODDS[("mlb", "s2")] = dict(spread=1.5, spread_odds=-110,  # legacy shape, no away price
                                    total=8.5, over_odds=-105, under_odds=-115)
    body = {"prediction_type": "spread", "confidence": 50, "wager_amount": 10}
    away = client.post("/mlb/games/s1/predict", json={**body, "pick": "CHC", "shown_line": -1.5, "shown_odds": -130})
    home = client.post("/mlb/games/s1/predict", json={**body, "pick": "STL", "shown_line": 1.5, "shown_odds": -110})
    legacy = client.post("/mlb/games/s2/predict", json={**body, "pick": "CHC", "shown_line": -1.5, "shown_odds": -110})
    assert away.status_code == home.status_code == legacy.status_code == 200
    assert away.json()["payout_multiplier"] == pytest.approx(round(100 / 130, 4))
    assert home.json()["payout_multiplier"] == pytest.approx(round(100 / 110, 4))
    assert legacy.json()["payout_multiplier"] == pytest.approx(round(100 / 110, 4))


def test_parlay_away_leg_priced_and_checked_at_away_price(pe):
    client, Session, games, odds_by_game, add = pe
    add("nfl", "1", spread_odds=-102, spread_away_odds=-118)
    add("nba", "2")
    body = {"wager_amount": 100, "legs": [
        leg("nfl", "1", "spread", "AWY", 3.0, -118),
        leg("nba", "2", "moneyline", "HOM", None, -150),
    ]}
    r = client.post("/parlays", json=body)
    assert r.status_code == 200, r.text
    db = Session()
    nfl_leg = db.query(ParlayLeg).filter(ParlayLeg.sport == "nfl").one()
    assert nfl_leg.odds_at_pick == -118
    db.close()


def test_parlay_slip_showing_shared_price_gets_409_with_away_price(pe):
    """What the slip shows must equal what the server charges; a stale/shared price is a 409."""
    client, Session, games, odds_by_game, add = pe
    add("nfl", "1", spread_odds=-102, spread_away_odds=-118)
    add("nba", "2")
    body = {"wager_amount": 100, "legs": [
        leg("nfl", "1", "spread", "AWY", 3.0, -102),
        leg("nba", "2", "moneyline", "HOM", None, -150),
    ]}
    r = client.post("/parlays", json=body)
    assert r.status_code == 409
    moved = r.json()["error"]["moved"][0]
    assert (moved["old_odds"], moved["new_odds"]) == (-102, -118)
    assert db_count(Session) == 0


def test_parlay_home_leg_and_missing_away_price_keep_shared_price(pe):
    client, Session, games, odds_by_game, add = pe
    add("nfl", "1", spread_odds=-102, spread_away_odds=-118)
    add("nba", "2", spread_odds=-110)  # no away price at all: legacy behaviour
    body = {"wager_amount": 100, "legs": [
        leg("nfl", "1", "spread", "HOM", -3.0, -102),
        leg("nba", "2", "spread", "AWY", 3.0, -110),
    ]}
    r = client.post("/parlays", json=body)
    assert r.status_code == 200, r.text


def db_count(Session):
    db = Session()
    n = db.query(Prediction).count()
    db.close()
    return n


# --- schema / persistence --------------------------------------------------------------------

def test_baseline_preserves_nullable_away_spread_price():
    eng = pg_engine()
    with eng.begin() as conn:
        conn.execute(text("INSERT INTO game_odds (game_id,sport,spread,spread_odds) "
                          "VALUES ('g','nfl',-3,-110)"))
    upgrade_to_head(eng.url)
    upgrade_to_head(eng.url)
    with eng.connect() as conn:
        cols = set(conn.execute(text("SELECT column_name FROM information_schema.columns "
                                     "WHERE table_schema='public' AND table_name='game_odds'")).scalars())
        row = conn.execute(text("SELECT spread_odds,spread_away_odds FROM game_odds")).one()
    assert "spread_away_odds" in cols
    assert tuple(row) == (-110, None)
