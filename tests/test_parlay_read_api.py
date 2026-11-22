"""Read API contract tests for parlay predictions on /my-predictions."""

from tests._pgdb import pg_engine
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import main
from src.core import parlay
from src.core.database import get_db
from src.models import ParlayLeg, Prediction

PAST = datetime.utcnow() - timedelta(hours=1)
FUTURE = datetime.utcnow() + timedelta(hours=5)

LEG_KEYS = {"id", "sport", "game_id", "game_name", "market", "pick", "line", "display_line",
            "odds_at_pick", "leg_status", "void_reason", "game_start_time", "game_state",
            "home_abbr", "away_abbr", "home_score", "away_score", "status_detail", "cover_hint",
            "placed_live", "odds_source", "odds_provider", "odds_as_of"}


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

    games = {"raise": False}

    def make_fake(sport):
        async def fake(game_id, **kwargs):
            if games["raise"]:
                raise RuntimeError("boom")
            return games.get((sport, game_id))
        return fake

    monkeypatch.setattr(main.data, "get_game_summary", make_fake("nfl"))
    monkeypatch.setattr(main.nba_data, "get_game_summary", make_fake("nba"))
    monkeypatch.setattr(main.mlb_data, "get_game_summary", make_fake("mlb"))
    main.app.dependency_overrides[get_db] = override_db
    yield TestClient(main.app), Session, games
    main.app.dependency_overrides.pop(get_db, None)


def _live(hs, as_, state="in"):
    return {"status": {"state": state, "detail": "Q3 4:12"},
            "homeTeam": {"abbreviation": "HOM", "score": hs},
            "awayTeam": {"abbreviation": "AWY", "score": as_}}


def _add(Session, legs, **pred_kw):
    """legs: dicts of ParlayLeg kwargs. Returns prediction id."""
    db = Session()
    user = main.get_or_create_dev_user(db)
    kw = dict(prediction_type="parlay", sport="mixed", game_id="parlay", game_name="P",
              pick=f"{len(legs)} legs", wager_amount=100.0, game_start_time=PAST,
              parlay_decimal_placed=3.0, created_at=datetime.utcnow())
    kw.update(pred_kw)
    pred = Prediction(**kw)
    pred.users.append(user)
    db.add(pred)
    db.flush()
    for i, leg in enumerate(legs):
        base = dict(prediction_id=pred.id, sport="nfl", game_id=f"g{i}", game_name="AWY @ HOM",
                    game_start_time=PAST, market="moneyline", pick="HOM", odds_at_pick=-110,
                    decimal_at_pick=1.9, leg_status="pending")
        base.update(leg)
        db.add(ParlayLeg(**base))
    db.commit()
    pid = pred.id
    db.close()
    return pid


def _get(client):
    r = client.get("/my-predictions")
    assert r.status_code == 200, r.text
    return r.json()["predictions"]


def test_open_parlay_contract(env):
    client, Session, games = env
    _add(Session, [{"game_start_time": FUTURE}, {"game_start_time": FUTURE, "game_id": "g1"}])
    p = _get(client)[0]
    assert p["parlay_status"] == "open" and p["parlay_busted"] is False
    assert p["parlay_decimal"] == 3.0
    assert p["parlay_american"] == parlay.decimal_to_american(3.0)
    assert len(p["parlay_legs"]) == 2
    for leg in p["parlay_legs"]:
        assert set(leg) == LEG_KEYS
        assert leg["leg_status"] == "pending" and leg["game_state"] is None
        assert leg["cover_hint"] is None
        assert all(leg[k] is None for k in ("placed_live", "odds_source", "odds_provider", "odds_as_of"))


def test_lost_leg_still_open_and_busted(env):
    client, Session, _ = env
    _add(Session, [{"leg_status": "lost", "game_start_time": PAST,
                    "home_score_final": 10, "away_score_final": 20},
                   {"game_start_time": FUTURE}])
    p = _get(client)[0]
    assert p["parlay_status"] == "open" and p["parlay_busted"] is True
    assert p["parlay_legs"][0]["game_state"] == "post"
    assert p["parlay_legs"][0]["home_score"] == 10


def test_live_leg_cover_hint_away_spread(env):
    client, Session, games = env
    # stored line is HOME perspective: HOM -3.5, pick AWY => display +3.5 for away
    _add(Session, [{"market": "spread", "pick": "AWY", "line": -3.5, "game_id": "gl"},
                   {"game_start_time": FUTURE, "game_id": "gf"}])
    games[("nfl", "gl")] = _live(hs=20, as_=10)
    p = _get(client)[0]
    leg = p["parlay_legs"][0]
    assert leg["game_state"] == "in" and (leg["home_score"], leg["away_score"]) == (20, 10)
    assert leg["status_detail"] == "Q3 4:12"
    assert leg["display_line"] == 3.5 and leg["line"] == -3.5
    assert leg["cover_hint"] == "not_covering"
    games[("nfl", "gl")] = _live(hs=20, as_=18)
    assert _get(client)[0]["parlay_legs"][0]["cover_hint"] == "covering"


@pytest.mark.parametrize("is_correct,void_reason,final,status", [
    (True, None, 4.0, "won"),
    (False, None, None, "lost"),
    (None, "all_legs_void_or_push", 1.0, "void"),
    (None, None, 1.0, "refund"),
])
def test_settled_statuses(env, is_correct, void_reason, final, status):
    client, Session, _ = env
    _add(Session, [{"leg_status": "won"}, {"leg_status": "won"}], resolved_at=datetime.utcnow(),
         is_correct=is_correct, void_reason=void_reason, parlay_decimal_final=final)
    p = _get(client)[0]
    assert p["parlay_status"] == status
    assert p["parlay_decimal"] == (final or 3.0)


def test_summary_failure_gives_null_live_fields(env):
    client, Session, games = env
    _add(Session, [{"game_id": "gl"}, {"game_id": "gm"}])
    games["raise"] = True
    p = _get(client)[0]
    assert p["parlay_status"] == "open"
    for leg in p["parlay_legs"]:
        assert leg["game_state"] is None and leg["home_score"] is None
        assert leg["cover_hint"] is None
        assert all(leg[k] is None for k in ("placed_live", "odds_source", "odds_provider", "odds_as_of"))


def test_straight_pick_has_null_parlay_fields(env):
    client, Session, _ = env
    db = Session()
    user = main.get_or_create_dev_user(db)
    pred = Prediction(game_id="gs", sport="nfl", game_name="A @ B", prediction_type="moneyline",
                      pick="B", wager_amount=10, created_at=datetime.utcnow())
    pred.users.append(user)
    db.add(pred)
    db.commit()
    db.close()
    p = _get(client)[0]
    for k in ("parlay_legs", "parlay_status", "parlay_busted", "parlay_decimal", "parlay_american"):
        assert p[k] is None
