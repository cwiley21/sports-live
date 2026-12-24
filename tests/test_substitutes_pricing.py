"""Plan 30-05: pick/parlay pricing reads the same stored row as the GET route, 8-hour max age."""
from datetime import datetime, timedelta

import pytest

import main
from src.models import GameOdds, ParlayLeg, Prediction

from tests.test_mlb_picks import ESPN_ODDS, _mlb_game, _picks_made, env  # noqa: F401

PICK = {"prediction_type": "moneyline", "pick": "STL", "wager_amount": 10}


@pytest.fixture
def setup(env, monkeypatch):
    client, Session, games = env
    games[("mlb", "g1")] = _mlb_game("g1")  # STL home, CHC away
    calls = []

    async def fake(game_id, sport, **kw):
        calls.append(1)
        return None

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", fake)
    return client, Session, calls


def _seed(Session, age=timedelta(minutes=5), fetched=True, **kw):
    db = Session()
    vals = dict(home_ml_odds=-150, away_ml_odds=130, source="the-odds-api")
    vals.update(kw)
    db.add(GameOdds(game_id="g1", sport="mlb",
                    fetched_at=(datetime.utcnow() - age) if fetched else None, **vals))
    db.commit()
    db.close()


def _n(Session):
    db = Session()
    n = (db.query(Prediction).count(), db.query(ParlayLeg).count())
    db.close()
    return n


def _parlay(odds=-150):
    return {"wager_amount": 10, "legs": [
        {"sport": "mlb", "game_id": "g1", "market": "moneyline", "pick": "STL", "line": None, "odds": odds},
        {"sport": "mlb", "game_id": "g1", "market": "over_under", "pick": "OVER", "line": 8.5, "odds": -105}]}


def test_pricing_same_row_as_get(setup):
    client, Session, _ = setup
    _seed(Session)
    shown = client.get("/mlb/games/g1/odds").json()["home_ml_odds"]
    r = client.post("/mlb/games/g1/predict", json={**PICK, "shown_odds": shown})
    assert r.status_code == 200, r.text


def test_moved_stored_price_409(setup):
    client, Session, _ = setup
    _seed(Session)
    r = client.post("/mlb/games/g1/predict", json={**PICK, "shown_odds": -140})
    assert r.status_code == 409
    assert _n(Session) == (0, 0)


def test_no_row_no_espn_400(setup):
    client, Session, _ = setup
    r = client.post("/mlb/games/g1/predict", json={**PICK, "shown_odds": -150})
    assert r.status_code == 400
    assert "Odds not available" in r.text


def test_fresh_row_accepted(setup):
    client, Session, _ = setup
    _seed(Session, age=timedelta(hours=7, minutes=59))
    assert client.post("/mlb/games/g1/predict", json={**PICK, "shown_odds": -150}).status_code == 200


def test_old_row_refused(setup):
    client, Session, _ = setup
    _seed(Session, age=timedelta(hours=8, minutes=1), total=8.5, over_odds=-105, under_odds=-115)
    r = client.post("/mlb/games/g1/predict", json={**PICK, "shown_odds": -150})
    assert r.status_code == 400
    err = r.json()["error"]
    assert err["code"] == "odds_stale" and err["message"].startswith("Odds are out of date")
    assert _n(Session) == (0, 0)
    r = client.post("/parlays", json=_parlay())
    assert r.status_code == 400
    assert "Odds are out of date" in r.text
    assert _n(Session) == (0, 0)


def test_age_check_before_moved(setup):
    client, Session, _ = setup
    _seed(Session, age=timedelta(hours=9))
    r = client.post("/mlb/games/g1/predict", json={**PICK, "shown_odds": -999})
    assert r.status_code == 400


def test_missing_fetched_at_not_refused(setup):
    client, Session, _ = setup
    _seed(Session, fetched=False)
    assert client.post("/mlb/games/g1/predict", json={**PICK, "shown_odds": -150}).status_code == 200
