from datetime import datetime, timedelta, timezone

from tests._pgdb import pg_engine

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
from src.core.database import get_db
from src.models import GameOdds, PlayerProp, Prediction, User


def _start(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%MZ")


@pytest.fixture
def env(monkeypatch):
    engine = pg_engine()

    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    games = {}

    def make_fake(sport):
        async def fake(game_id, **kwargs):
            return games.get((sport, game_id))
        return fake

    monkeypatch.setattr(main.data, "get_game_summary", make_fake("nfl"))
    monkeypatch.setattr(main.nba_data, "get_game_summary", make_fake("nba"))
    monkeypatch.setattr(main.mlb_data, "get_game_summary", make_fake("mlb"))
    ESPN_ODDS.clear()

    async def fake_espn(game_id, sport, **kwargs):
        return ESPN_ODDS.get((sport, game_id))

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", fake_espn)
    main.app.dependency_overrides[get_db] = override_db
    yield TestClient(main.app), Session, games
    main.app.dependency_overrides.pop(get_db, None)


ESPN_ODDS = {}  # (sport, game_id) -> ESPN odds payload the slip would show


def _mlb_game(gid, hours=3, season_type=2, club=True):
    return {
        "id": gid, "name": "Cubs at Cardinals", "startTime": _start(hours),
        "seasonType": season_type, "isClubGame": club,
        "homeTeam": {"abbreviation": "STL"}, "awayTeam": {"abbreviation": "CHC"},
    }


def _odds(Session, gid, sport, spread=1.5, total=8.5):
    ESPN_ODDS[(sport, gid)] = {
        "home_ml_odds": -150, "away_ml_odds": 130, "spread": spread, "spread_odds": -110,
        "total": total, "over_odds": -105, "under_odds": -115,
    }
    db = Session()
    db.add(GameOdds(game_id=gid, sport=sport, home_ml_odds=-150, away_ml_odds=130,
                    spread=spread, spread_odds=-110, total=total, over_odds=-105, under_odds=-115))
    db.commit()
    db.close()


def _picks_made(Session):
    db = Session()
    user = db.query(User).first()
    n = main.get_or_create_bankroll(db, user).picks_made if user else 0
    db.close()
    return n


BODY = {"prediction_type": "moneyline", "pick": "STL", "confidence": 50, "wager_amount": 10, "shown_odds": -150}


def test_mlb_predict_success(env):
    client, Session, games = env
    games[("mlb", "m1")] = _mlb_game("m1")
    _odds(Session, "m1", "mlb")
    r = client.post("/mlb/games/m1/predict", json=BODY)
    assert r.status_code == 200, r.text
    db = Session()
    p = db.query(Prediction).one()
    assert p.sport == "mlb" and p.game_start_time is not None
    assert p.payout_multiplier == pytest.approx(100 / 150, abs=1e-3)
    db.close()
    assert _picks_made(Session) == 1


def test_mlb_predict_after_first_pitch_400(env):
    """PREGAME-FALLBACK TEST: the fake game has a past startTime and no status state, so
    _game_phase returns pregame and the legacy _assert_game_not_started path runs; it does NOT
    cover a live game."""
    client, Session, games = env
    games[("mlb", "m1")] = _mlb_game("m1", hours=-1)
    r = client.post("/mlb/games/m1/predict", json=BODY)
    assert r.status_code == 400 and "already started" in r.text


def test_mlb_predict_live_state_without_placement_keeps_legacy_error(env, monkeypatch):
    client, Session, games = env
    game = _mlb_game("m1", hours=-1)
    game["status"] = {"state": "in"}
    games[("mlb", "m1")] = game
    fetched = []

    async def no_live(*a, **k):
        fetched.append(a)
        raise AssertionError("no live fetch without placement")

    monkeypatch.setattr(main.live_quotes, "get_live_quote", no_live)
    r = client.post("/mlb/games/m1/predict", json=BODY)
    assert r.status_code == 400 and r.json()["error"] == "Game has already started; picks cannot be made"
    assert fetched == []


def test_mlb_predict_404(env):
    client, _, _ = env
    assert client.post("/mlb/games/nope/predict", json=BODY).status_code == 404


def _sgp_body(ids):
    return {"play_type": "power", "wager_amount": 10,
            "picks": [{"player_prop_id": i, "pick": "more"} for i in ids]}


def _props(Session, gid, sport, n=2):
    db = Session()
    ids = []
    for i in range(n):
        pr = PlayerProp(game_id=gid, sport=sport, player_id=str(i), player_name=f"P{i}",
                        team="STL", stat_type="batter_hits", line=0.5, price=-120)
        db.add(pr)
        db.commit()
        ids.append(pr.id)
    db.close()
    return ids


@pytest.mark.parametrize("route", ["predict", "sgp"])
def test_spring_training_rejected(env, route):
    client, Session, games = env
    games[("mlb", "m1")] = _mlb_game("m1", season_type=1)
    if route == "predict":
        r = client.post("/mlb/games/m1/predict", json=BODY)
    else:
        r = client.post("/mlb/games/m1/sgp", json=_sgp_body(_props(Session, "m1", "mlb")))
    assert r.status_code == 400 and "Spring training" in r.text
    assert _picks_made(Session) == 0


@pytest.mark.parametrize("route", ["predict", "sgp"])
def test_all_star_rejected(env, route):
    client, Session, games = env
    games[("mlb", "m1")] = _mlb_game("m1", club=False)
    if route == "predict":
        r = client.post("/mlb/games/m1/predict", json=BODY)
    else:
        r = client.post("/mlb/games/m1/sgp", json=_sgp_body(_props(Session, "m1", "mlb")))
    assert r.status_code == 400 and "not an MLB club game" in r.text


@pytest.mark.parametrize("season_type", [2, 3])
def test_regular_and_postseason_allowed(env, season_type):
    client, Session, games = env
    games[("mlb", "m1")] = _mlb_game("m1", season_type=season_type)
    _odds(Session, "m1", "mlb")
    assert client.post("/mlb/games/m1/predict", json=BODY).status_code == 200


def test_doubleheader_game2_stays_open(env):
    client, Session, games = env
    games[("mlb", "g1")] = _mlb_game("g1", hours=-1)
    games[("mlb", "g2")] = _mlb_game("g2", hours=4)
    _odds(Session, "g2", "mlb")
    assert client.post("/mlb/games/g1/predict", json=BODY).status_code == 400
    assert client.post("/mlb/games/g2/predict", json=BODY).status_code == 200


def test_mlb_sgp_success_and_rejects_foreign_prop(env):
    client, Session, games = env
    games[("mlb", "m1")] = _mlb_game("m1")
    ids = _props(Session, "m1", "mlb")
    r = client.post("/mlb/games/m1/sgp", json=_sgp_body(ids))
    assert r.status_code == 200, r.text
    db = Session()
    assert db.query(Prediction).one().sport == "mlb"
    db.close()
    bad = _props(Session, "m1", "nba")
    r = client.post("/mlb/games/m1/sgp", json=_sgp_body(bad))
    assert r.status_code == 400 and "does not belong" in r.text


def test_zero_balance_guard(env):
    client, Session, games = env
    games[("mlb", "m1")] = _mlb_game("m1")
    _odds(Session, "m1", "mlb")
    assert client.post("/mlb/games/m1/predict", json=BODY).status_code == 200
    db = Session()
    user = db.query(User).first()
    br = main.get_or_create_bankroll(db, user)
    br.current_balance = 0
    db.commit()
    db.close()
    assert client.post("/mlb/games/m1/predict", json=BODY).status_code == 400


@pytest.mark.parametrize("sport,prefix", [("nfl", ""), ("nba", "/nba"), ("mlb", "/mlb")])
def test_line_snapshot_all_sports(env, sport, prefix):
    client, Session, games = env
    gid = f"snap-{sport}"
    games[(sport, gid)] = {**_mlb_game(gid), "seasonType": 2}
    _odds(Session, gid, sport, spread=1.5, total=8.5)
    r1 = client.post(f"{prefix}/games/{gid}/predict",
                     json={"prediction_type": "spread", "pick": "STL", "wager_amount": 10,
                           "shown_line": 1.5, "shown_odds": -110})
    r2 = client.post(f"{prefix}/games/{gid}/predict",
                     json={"prediction_type": "over_under", "pick": "OVER", "wager_amount": 10,
                           "shown_line": 8.5, "shown_odds": -105})
    assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
    db = Session()
    preds = {p.prediction_type: p for p in db.query(Prediction).filter(Prediction.sport == sport)}
    assert preds["spread"].line_spread == 1.5
    assert preds["over_under"].line_total == 8.5
    db.close()
