"""Plan 30-12: NFL pick, SGP and parlay placement read nflverse, kickoff lock kept."""
from datetime import datetime, timedelta, timezone

import pytest

import main
import src.core.database as core_db
from src.data import db_substitutes
from src.models import GameOdds, NflverseGame, ParlayLeg, PlayerProp, Prediction

from tests.test_mlb_picks import _mlb_game, _picks_made, _sgp_body, env  # noqa: F401

NOW = datetime(2026, 9, 12, 12, 0, tzinfo=timezone.utc)
STARTED = "Game has already started; picks cannot be made"


def _row(espn, kickoff, scores=None, home="KC", away="BAL"):
    return NflverseGame(
        game_id=f"nflv-{espn}", season=2026, season_type="REG", week=1,
        gameday=datetime(2026, 9, 12), home_team=home, away_team=away, espn=espn,
        home_score=None if scores is None else scores[0],
        away_score=None if scores is None else scores[1], kickoff_utc=kickoff)


# ---- reader ----------------------------------------------------------------

@pytest.fixture
def lab_db(pg_session):
    try:
        yield pg_session
    finally:
        pg_session.rollback()


def test_placement_game_future(lab_db):
    lab_db.add(_row("9101", NOW + timedelta(hours=3)))
    lab_db.commit()
    g = db_substitutes.nfl_placement_game(lab_db, "9101", NOW)
    assert g["startTime"].startswith("2026-09-12T15:00") and g["status"]["state"] == "pre"
    assert g["homeTeam"]["abbreviation"] == "KC"


def test_placement_game_unknown_none(lab_db):
    assert db_substitutes.nfl_placement_game(lab_db, "9199", NOW) is None


def test_placement_game_no_kickoff_none(lab_db):
    lab_db.add(_row("9102", None))
    lab_db.commit()
    assert db_substitutes.nfl_placement_game(lab_db, "9102", NOW) is None


def test_placement_game_kickoff_passed_returned(lab_db):
    lab_db.add(_row("9103", NOW - timedelta(hours=1)))
    lab_db.commit()
    g = db_substitutes.nfl_placement_game(lab_db, "9103", NOW)
    assert g is not None and g["status"]["state"] == "pre"


def test_placement_game_final_state_post(lab_db):
    lab_db.add(_row("9104", NOW - timedelta(hours=5), scores=(27, 20)))
    lab_db.commit()
    assert db_substitutes.nfl_placement_game(lab_db, "9104", NOW)["status"]["state"] == "post"


# ---- routes ----------------------------------------------------------------

@pytest.fixture
def pe(env, monkeypatch):
    client, Session, games = env
    calls = []

    async def poison_summary(game_id, **kw):
        calls.append(("summary", game_id))
        return games.get(("nfl", game_id))

    async def poison_espn_odds(*a, **k):
        calls.append(("espn_odds",))
        return None

    async def poison_fetch(*a, **k):
        calls.append(("fetch_game_odds",))
        return None

    monkeypatch.setattr(main.data, "get_game_summary", poison_summary)
    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", poison_espn_odds)
    monkeypatch.setattr(main.odds_data, "fetch_game_odds", poison_fetch)
    monkeypatch.setattr(core_db, "SessionLocal", Session)
    return client, Session, games, calls


def _seed(Session, espn, kickoff_delta, scores=None, odds_age=timedelta(minutes=5), kickoff=True,
          home="KC", away="BAL", odds=True):
    db = Session()
    k = datetime.now(timezone.utc) + kickoff_delta if kickoff else None
    db.add(_row(espn, k, scores, home, away))
    if odds:
        db.add(GameOdds(game_id=espn, sport="nfl", home_ml_odds=-150, away_ml_odds=130,
                        source="the-odds-api", fetched_at=datetime.utcnow() - odds_age))
    db.commit()
    db.close()


PICK = {"prediction_type": "moneyline", "pick": "KC", "wager_amount": 10, "shown_odds": -150}


def test_predict_nfl_espn_poisoned(pe):
    client, Session, games, calls = pe
    _seed(Session, "9201", timedelta(hours=3))
    r = client.post("/games/9201/predict", json=PICK)
    assert r.status_code == 200, r.text
    db = Session()
    pred = db.query(Prediction).one()
    assert pred.game_name == "Baltimore Ravens at Kansas City Chiefs"
    assert pred.game_start_time is not None
    db.close()
    assert calls == []


def test_predict_kickoff_passed_rejected(pe):
    client, Session, games, calls = pe
    _seed(Session, "9202", timedelta(hours=-1))
    r = client.post("/games/9202/predict", json=PICK)
    assert r.status_code == 400 and STARTED in r.text
    assert _picks_made(Session) == 0
    assert calls == []


def test_predict_final_game_final_code(pe):
    client, Session, games, calls = pe
    _seed(Session, "9203", timedelta(hours=-5), scores=(27, 20))
    r = client.post("/games/9203/predict", json={**PICK, "placement": "pregame"})
    assert r.status_code == 400 and "game_final" in r.text
    r = client.post("/games/9203/predict", json=PICK)
    assert r.status_code == 400 and STARTED in r.text
    assert _picks_made(Session) == 0
    assert calls == []


def test_predict_unknown_game_falls_back_to_espn(pe):
    client, Session, games, calls = pe
    g = _mlb_game("9204")
    g["homeTeam"] = {"abbreviation": "KC"}
    g["awayTeam"] = {"abbreviation": "BAL"}
    games[("nfl", "9204")] = g
    db = Session()
    db.add(GameOdds(game_id="9204", sport="nfl", home_ml_odds=-150, away_ml_odds=130,
                    source="the-odds-api", fetched_at=datetime.utcnow()))
    db.commit()
    db.close()
    r = client.post("/games/9204/predict", json=PICK)
    assert r.status_code == 200, r.text
    assert calls == [("summary", "9204")]


def test_predict_no_kickoff_falls_back_to_espn(pe):
    client, Session, games, calls = pe
    _seed(Session, "9205", None, kickoff=False)
    g = _mlb_game("9205")
    g["homeTeam"] = {"abbreviation": "KC"}
    g["awayTeam"] = {"abbreviation": "BAL"}
    games[("nfl", "9205")] = g
    r = client.post("/games/9205/predict", json=PICK)
    assert r.status_code == 200, r.text
    assert calls == [("summary", "9205")]


def test_predict_old_odds_refused(pe):
    client, Session, games, calls = pe
    _seed(Session, "9206", timedelta(hours=3), odds_age=timedelta(hours=8, minutes=1))
    _seed(Session, "9207", timedelta(hours=3), odds_age=timedelta(hours=7, minutes=59))
    r = client.post("/games/9206/predict", json=PICK)
    assert r.status_code == 400 and "odds_stale" in r.text
    assert client.post("/games/9207/predict", json=PICK).status_code == 200
    assert calls == []


def _props(Session, gid):
    db = Session()
    ids = []
    for i in range(2):
        pr = PlayerProp(game_id=gid, sport="nfl", player_id=str(i), player_name=f"Pl{i}",
                        team="KC", stat_type="player_pass_yds", line=1.5 + i, price=-110)
        db.add(pr)
        db.commit()
        ids.append(pr.id)
    db.close()
    return ids


def test_sgp_nfl_espn_poisoned(pe):
    client, Session, games, calls = pe
    _seed(Session, "9301", timedelta(hours=3), odds=False)
    r = client.post("/games/9301/sgp", json=_sgp_body(_props(Session, "9301")))
    assert r.status_code == 200, r.text
    assert calls == []


def test_sgp_kickoff_passed_rejected(pe):
    client, Session, games, calls = pe
    _seed(Session, "9302", timedelta(hours=-1), odds=False)
    r = client.post("/games/9302/sgp", json=_sgp_body(_props(Session, "9302")))
    assert r.status_code == 400 and STARTED in r.text
    assert calls == []


def _leg(sport, gid, pick="KC", odds=-150):
    return {"sport": sport, "game_id": gid, "market": "moneyline", "pick": pick, "line": None, "odds": odds}


def _legs_made(Session):
    db = Session()
    n = db.query(ParlayLeg).count()
    db.close()
    return n


def test_parlay_nfl_legs_espn_poisoned(pe):
    client, Session, games, calls = pe
    _seed(Session, "9401", timedelta(hours=3))
    _seed(Session, "9402", timedelta(hours=4))
    r = client.post("/parlays", json={"wager_amount": 10, "legs": [_leg("nfl", "9401"), _leg("nfl", "9402")]})
    assert r.status_code == 200, r.text
    assert _legs_made(Session) == 2
    assert calls == []


def test_parlay_kickoff_passed_rejected(pe):
    client, Session, games, calls = pe
    _seed(Session, "9403", timedelta(hours=3))
    _seed(Session, "9404", timedelta(hours=-1))
    r = client.post("/parlays", json={"wager_amount": 10, "legs": [_leg("nfl", "9403"), _leg("nfl", "9404")]})
    assert r.status_code == 400 and STARTED in r.text
    assert _legs_made(Session) == 0
    assert calls == []


def test_parlay_mixed_nba_leg_uses_espn(pe, monkeypatch):
    client, Session, games, calls = pe
    _seed(Session, "9405", timedelta(hours=3))
    nba_calls = []
    g = _mlb_game("77")
    g["homeTeam"] = {"abbreviation": "HOM"}
    g["awayTeam"] = {"abbreviation": "AWY"}

    async def nba_summary(game_id, **kw):
        nba_calls.append(game_id)
        return g

    async def nba_odds(game_id, sport):
        return {"home_ml_odds": -150, "away_ml_odds": 130, "source": "fake", "fetched_at": None}

    monkeypatch.setattr(main.nba_data, "get_game_summary", nba_summary)
    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", nba_odds)
    r = client.post("/parlays", json={"wager_amount": 10,
                                      "legs": [_leg("nfl", "9405"), _leg("nba", "77", "HOM")]})
    assert r.status_code == 200, r.text
    assert nba_calls == ["77"]
    assert calls == []


def test_nba_predict_unchanged(pe, monkeypatch):
    client, Session, games, calls = pe
    g = _mlb_game("78")
    g["homeTeam"] = {"abbreviation": "HOM"}
    g["awayTeam"] = {"abbreviation": "AWY"}
    games[("nba", "78")] = g

    async def nba_odds(game_id, sport):
        return {"home_ml_odds": -150, "away_ml_odds": 130, "source": "fake", "fetched_at": None}

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", nba_odds)
    r = client.post("/nba/games/78/predict", json={**PICK, "pick": "HOM"})
    assert r.status_code == 200, r.text
    assert calls == []
