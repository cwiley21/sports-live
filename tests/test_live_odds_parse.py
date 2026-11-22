"""Parser and side-specific pricing for live Odds API quotes (Phase 10, plan 02)."""
import copy
import inspect
from datetime import datetime

import pytest

from src.core import live_odds
from src.core.live_odds import live_price, parse_odds_api_live_event


def _norm(name):
    return str(name or "").strip().lower()


def _synthetic_odds_api_event(home="Home Team", away="Away Team"):
    """SYNTHETIC: shape follows the provider docs, not a captured response; no real in-play
    Odds API response has been captured, and plan 10-10 checks the real one by hand."""
    return {
        "home_team": home,
        "away_team": away,
        "bookmakers": [
            {"key": "fanduel", "title": "FanDuel", "markets": [
                {"key": "h2h", "last_update": "2026-11-03T01:00:00Z", "outcomes": [
                    {"name": home, "price": -999}, {"name": away, "price": 888}]}]},
            {"key": "draftkings", "title": "DraftKings", "last_update": "2026-11-03T09:09:09Z",
             "markets": [
                {"key": "h2h", "last_update": "2026-11-03T02:00:01Z", "outcomes": [
                    {"name": home, "price": -600}, {"name": away, "price": 450}]},
                {"key": "spreads", "last_update": "2026-11-03T02:00:02Z", "outcomes": [
                    {"name": home, "price": 273, "point": -15.5},
                    {"name": away, "price": -391, "point": 15.5}]},
                {"key": "totals", "last_update": "2026-11-03T02:00:03+00:00", "outcomes": [
                    {"name": "Over", "price": 156, "point": 33.5},
                    {"name": "Under", "price": -210, "point": 33.5}]},
            ]},
        ],
    }


def _synthetic_event_for_sport(sport):
    """SYNTHETIC: same provider shape for every sport; only team names differ."""
    names = {"nfl": ("Chiefs", "Bills"), "nba": ("Lakers", "Celtics"), "mlb": ("Yankees", "Red Sox")}
    return _synthetic_odds_api_event(*names[sport])


def _parse(event, home="Home Team", away="Away Team", key="draftkings"):
    return parse_odds_api_live_event(event, _norm(home), _norm(away), key, _norm)


def _dk(event):
    return next(b for b in event["bookmakers"] if b["key"] == "draftkings")


def _market(event, key):
    return next(m for m in _dk(event)["markets"] if m["key"] == key)


def test_base_event_parses():
    q = _parse(_synthetic_odds_api_event())
    assert q["source"] == "the_odds_api"
    assert q["provider"] == "DraftKings"
    assert (q["home_ml_odds"], q["away_ml_odds"]) == (-600, 450)
    assert q["spread"] == -15.5
    assert q["spread_home_odds"] == 273
    assert q["spread_away_odds"] == -391
    assert q["total"] == 33.5
    assert q["over_odds"] == 156
    assert q["under_odds"] == -210
    mlu = q["market_last_update"]
    assert mlu["moneyline"] == datetime(2026, 11, 3, 2, 0, 1)
    assert mlu["spread"] == datetime(2026, 11, 3, 2, 0, 2)
    assert mlu["over_under"] == datetime(2026, 11, 3, 2, 0, 3)
    assert mlu["moneyline"].tzinfo is None
    assert datetime(2026, 11, 3, 9, 9, 9) not in mlu.values()


def test_pinned_bookmaker_absent_returns_none():
    assert _parse(_synthetic_odds_api_event(), key="betmgm") is None


def test_pinned_bookmaker_second_in_list_is_chosen():
    e = _synthetic_odds_api_event()
    assert e["bookmakers"][0]["key"] == "fanduel"
    assert _parse(e)["provider"] == "DraftKings"


def _mut_away_ml(e):
    for o in _market(e, "h2h")["outcomes"]:
        if o["name"] == "Away Team":
            o["price"] = 10000


def _mut_spread_away_price(e):
    for o in _market(e, "spreads")["outcomes"]:
        if o["name"] == "Away Team":
            del o["price"]


def _mut_spread_points(e):
    _market(e, "spreads")["outcomes"][1]["point"] = 14.5


def _mut_total_points(e):
    _market(e, "totals")["outcomes"][1]["point"] = 34.5


def _drop(key):
    def f(e):
        _dk(e)["markets"] = [m for m in _dk(e)["markets"] if m["key"] != key]
    return f


ML = ("home_ml_odds", "away_ml_odds")
SP = ("spread", "spread_home_odds", "spread_away_odds")
TT = ("total", "over_odds", "under_odds")


@pytest.mark.parametrize("mutate,dead,alive", [
    (_mut_away_ml, ML, SP + TT),
    (_mut_spread_away_price, SP, ML + TT),
    (_mut_spread_points, SP, ML + TT),
    (_mut_total_points, TT, ML + SP),
    (_drop("spreads"), SP, ML + TT),
    (_drop("h2h"), ML, SP + TT),
    (_drop("totals"), TT, ML + SP),
])
def test_bad_market_is_unavailable_others_survive(mutate, dead, alive):
    e = copy.deepcopy(_synthetic_odds_api_event())
    mutate(e)
    q = _parse(e)
    assert all(q[k] is None for k in dead)
    assert all(q[k] is not None for k in alive)


def test_all_markets_missing_gives_all_none_dict():
    e = _synthetic_odds_api_event()
    _dk(e)["markets"] = []
    q = _parse(e)
    assert q is not None
    assert all(q[k] is None for k in ML + SP + TT)
    assert q["provider"] == "DraftKings"


@pytest.mark.parametrize("bad", [10000, -10000, 99, 150.5, True, "250", None, float("nan")])
def test_bad_prices_are_unavailable(bad):
    e = _synthetic_odds_api_event()
    _market(e, "h2h")["outcomes"][0]["price"] = bad
    q = _parse(e)
    assert q["home_ml_odds"] is None and q["away_ml_odds"] is None


def test_live_price_sides():
    q = _parse(_synthetic_odds_api_event())
    assert live_price(q, "spread", "home", "HOME", "AWAY") == (-15.5, 273)
    assert live_price(q, "spread", "away", "HOME", "AWAY") == (-15.5, -391)
    assert live_price(q, "moneyline", "HOME", "HOME", "AWAY") == (None, -600)
    assert live_price(q, "moneyline", "away", "HOME", "AWAY") == (None, 450)
    assert live_price(q, "over_under", "over", "HOME", "AWAY") == (33.5, 156)
    assert live_price(q, "over_under", "UNDER", "HOME", "AWAY") == (33.5, -210)
    assert live_price(q, "over_under", "push", "HOME", "AWAY") == (None, None)
    assert live_price(q, "moneyline", "XYZ", "HOME", "AWAY") == (None, None)
    assert live_price(q, "player_prop", "HOME", "HOME", "AWAY") == (None, None)


def test_live_price_no_fallback_between_spread_sides():
    q = _parse(_synthetic_odds_api_event())
    q["spread_away_odds"] = None
    assert live_price(q, "spread", "AWAY", "HOME", "AWAY")[1] is None
    assert live_price(q, "spread", "HOME", "HOME", "AWAY")[1] == 273


@pytest.mark.parametrize("sport", ["nfl", "nba", "mlb"])
def test_same_rule_for_every_sport(sport):
    e = _synthetic_event_for_sport(sport)
    home, away = e["home_team"], e["away_team"]
    q = _parse(e, home, away)
    assert q["spread"] == -15.5 and q["total"] == 33.5
    assert live_price(q, "spread", away.upper(), home.upper(), away.upper()) == (-15.5, -391)
    params = inspect.signature(parse_odds_api_live_event).parameters
    assert "sport" not in params
    assert "sport" not in inspect.signature(live_price).parameters


def test_markets_constant_has_no_props():
    assert live_odds.MARKETS == ("moneyline", "spread", "over_under")
