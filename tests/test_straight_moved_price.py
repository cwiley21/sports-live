"""Straight pregame picks get the same moved-price check as parlay legs.

The slip shows ESPN's price. The server prices a straight pick from that same source, compares it
with the line/odds the client was shown, and answers 409 odds_moved (nothing written) when they
differ. The stored GameOdds row (Odds API) is consulted first (plan 30-05); ESPN only without a row.
"""
import pytest

import main
from src.models import GameOdds, Prediction

from tests.test_mlb_picks import ESPN_ODDS, _mlb_game, _picks_made, env  # noqa: F401

ROUTES = [("nfl", ""), ("nba", "/nba"), ("mlb", "/mlb")]
SPREAD = dict(spread=-3.0, spread_odds=-102, spread_away_odds=-118)  # home STL -3.0


def _setup(env, sport="mlb", gid="g1", **odds):
    client, Session, games = env
    games[(sport, gid)] = _mlb_game(gid)  # STL home, CHC away
    ESPN_ODDS[(sport, gid)] = {"home_ml_odds": -150, "away_ml_odds": 130, "total": 8.5,
                               "over_odds": -105, "under_odds": -115, **odds}
    return client, Session


def _count(Session):
    db = Session()
    n = db.query(Prediction).count()
    db.close()
    return n


@pytest.mark.parametrize("sport,prefix", ROUTES)
def test_straight_at_shown_price_succeeds_and_stores_it(env, sport, prefix):
    client, Session = _setup(env, sport, **SPREAD)
    r = client.post(f"{prefix}/games/g1/predict", json={
        "prediction_type": "spread", "pick": "STL", "wager_amount": 10,
        "shown_line": -3.0, "shown_odds": -102})
    assert r.status_code == 200, r.text
    assert r.json()["payout_multiplier"] == pytest.approx(round(100 / 102, 4))
    db = Session()
    p = db.query(Prediction).one()
    assert p.payout_multiplier == pytest.approx(100 / 102, abs=1e-4)
    assert p.line_spread == -3.0
    db.close()


@pytest.mark.parametrize("sport,prefix", ROUTES)
def test_moved_price_gives_409_and_writes_nothing(env, sport, prefix):
    client, Session = _setup(env, sport, **SPREAD)
    r = client.post(f"{prefix}/games/g1/predict", json={
        "prediction_type": "moneyline", "pick": "STL", "wager_amount": 10, "shown_odds": -140})
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "odds_moved" and err["message"]
    assert err["moved"] == [{
        "sport": sport, "game_id": "g1", "market": "moneyline", "pick": "STL",
        "old_line": None, "old_odds": -140, "new_line": None, "new_odds": -150}]
    assert _count(Session) == 0
    assert _picks_made(Session) == 0


def test_moved_line_gives_409_with_old_and_new_line(env):
    client, Session = _setup(env, **SPREAD)
    r = client.post("/mlb/games/g1/predict", json={
        "prediction_type": "spread", "pick": "STL", "wager_amount": 10,
        "shown_line": -2.5, "shown_odds": -102})
    assert r.status_code == 409
    m = r.json()["error"]["moved"][0]
    assert (m["old_line"], m["new_line"], m["old_odds"], m["new_odds"]) == (-2.5, -3.0, -102, -102)
    assert _count(Session) == 0


def test_resend_with_new_values_places(env):
    client, Session = _setup(env, **SPREAD)
    body = {"prediction_type": "moneyline", "pick": "STL", "wager_amount": 10, "shown_odds": -140}
    assert client.post("/mlb/games/g1/predict", json=body).status_code == 409
    m = client.post("/mlb/games/g1/predict", json=body).json()["error"]["moved"][0]
    r = client.post("/mlb/games/g1/predict", json={**body, "shown_odds": m["new_odds"]})
    assert r.status_code == 200
    assert _count(Session) == 1


def test_away_spread_checked_against_away_price(env):
    client, Session = _setup(env, **SPREAD)
    away = {"prediction_type": "spread", "pick": "CHC", "wager_amount": 10, "shown_line": 3.0}
    # The home price (-102) is what a stale slip would show: moved to the away price -118.
    r = client.post("/mlb/games/g1/predict", json={**away, "shown_odds": -102})
    assert r.status_code == 409
    m = r.json()["error"]["moved"][0]
    assert (m["old_odds"], m["new_odds"], m["new_line"]) == (-102, -118, 3.0)
    assert _count(Session) == 0
    ok = client.post("/mlb/games/g1/predict", json={**away, "shown_odds": -118})
    assert ok.status_code == 200
    assert ok.json()["payout_multiplier"] == pytest.approx(round(100 / 118, 4))


def test_stored_odds_row_is_used_for_pricing(env):
    """Plan 30-05: the stored row wins over ESPN, so the old ESPN price is now a moved price."""
    from datetime import datetime
    client, Session = _setup(env, **SPREAD)
    db = Session()
    db.add(GameOdds(game_id="g1", sport="mlb", home_ml_odds=-300, away_ml_odds=250,
                    fetched_at=datetime.utcnow()))
    db.commit()
    db.close()
    body = {"prediction_type": "moneyline", "pick": "STL", "wager_amount": 10}
    assert client.post("/mlb/games/g1/predict", json={**body, "shown_odds": -150}).status_code == 409
    r = client.post("/mlb/games/g1/predict", json={**body, "shown_odds": -300})
    assert r.status_code == 200
    assert r.json()["payout_multiplier"] == pytest.approx(round(100 / 300, 4))


def test_nba_pricing_ignores_stored_row(env):
    """D-30R-2: NBA prices from ESPN (as before Phase 30). A stored row, even an old one, is not
    used and never triggers odds_stale, so the ESPN price shown by the NBA slip places."""
    from datetime import datetime, timedelta
    client, Session = _setup(env, sport="nba", **SPREAD)
    db = Session()
    db.add(GameOdds(game_id="g1", sport="nba", home_ml_odds=-300, away_ml_odds=250,
                    fetched_at=datetime.utcnow() - timedelta(hours=9)))
    db.commit()
    db.close()
    body = {"prediction_type": "moneyline", "pick": "STL", "wager_amount": 10, "shown_odds": -150}
    r = client.post("/nba/games/g1/predict", json=body)
    assert r.status_code == 200, r.text
    r = client.post("/parlays", json={"wager_amount": 10, "legs": [
        {"sport": "nba", "game_id": "g1", "market": "moneyline", "pick": "STL", "line": None, "odds": -150},
        {"sport": "nba", "game_id": "g1", "market": "over_under", "pick": "OVER", "line": 8.5, "odds": -105}]})
    assert r.status_code == 200, r.text


def test_missing_shown_odds_is_refused(env):
    client, Session = _setup(env, **SPREAD)
    r = client.post("/mlb/games/g1/predict", json={
        "prediction_type": "moneyline", "pick": "STL", "wager_amount": 10})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "odds_required"
    assert _count(Session) == 0


def test_spread_without_shown_line_is_moved(env):
    client, Session = _setup(env, **SPREAD)
    r = client.post("/mlb/games/g1/predict", json={
        "prediction_type": "spread", "pick": "STL", "wager_amount": 10, "shown_odds": -102})
    assert r.status_code == 409
    assert _count(Session) == 0


def test_no_current_odds_is_400(env):
    client, Session, games = env
    games[("mlb", "g9")] = _mlb_game("g9")
    r = client.post("/mlb/games/g9/predict", json={
        "prediction_type": "moneyline", "pick": "STL", "wager_amount": 10, "shown_odds": -150})
    assert r.status_code == 400
    assert _count(Session) == 0


def test_bad_pick_is_400(env):
    client, Session = _setup(env, **SPREAD)
    r = client.post("/mlb/games/g1/predict", json={
        "prediction_type": "moneyline", "pick": "ZZZ", "wager_amount": 10, "shown_odds": -150})
    assert r.status_code == 400
    assert _count(Session) == 0
