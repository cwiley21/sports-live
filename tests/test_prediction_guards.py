
from tests._pgdb import pg_engine
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

import main
from src.models import User


def _iso(delta_minutes):
    return (datetime.now(timezone.utc) + timedelta(minutes=delta_minutes)).isoformat()


def test_started_game_rejected():
    with pytest.raises(HTTPException) as exc:
        main._assert_game_not_started({"startTime": _iso(-1)})
    assert exc.value.status_code == 400


def test_future_and_missing_start_allowed():
    main._assert_game_not_started({"startTime": _iso(30)})
    main._assert_game_not_started({})
    main._assert_game_not_started({"startTime": "garbage"})


def test_z_suffix_start_parsed():
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%MZ")
    with pytest.raises(HTTPException):
        main._assert_game_not_started({"startTime": past})


def test_bankroll_gate_and_pick_count():
    engine = pg_engine()

    db = sessionmaker(bind=engine)()
    user = User(username="u", email="u@example.com")
    db.add(user)
    db.commit()

    br = main._enforce_bankroll_or_raise(db, user)
    assert br.picks_made == 0
    main._record_pick(db, br)
    assert main.get_or_create_bankroll(db, user).picks_made == 1

    br.current_balance = 0
    db.commit()
    with pytest.raises(HTTPException) as exc:
        main._enforce_bankroll_or_raise(db, user)
    assert exc.value.status_code == 400
    # shared bankroll: a zero balance blocks picks in every sport (same gate for NFL and NBA)
    with pytest.raises(HTTPException):
        main._enforce_bankroll_or_raise(db, user)


def test_create_prediction_route_persists_espn_start_time(monkeypatch):
    """Regression: ESPN startTime ('...T00:15Z' string) and a summary with no header
    name must not 500 the create route on DateTime/NOT NULL columns."""
    from fastapi.testclient import TestClient
    from src.core.database import get_db

    engine = pg_engine()

    Session = sessionmaker(bind=engine)

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    start = (datetime.now(timezone.utc) + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%MZ")

    async def fake_summary(game_id, **kwargs):
        return {"id": game_id, "name": "Buffalo Bills at Los Angeles Rams", "startTime": start,
                "homeTeam": {"abbreviation": "LAR"}, "awayTeam": {"abbreviation": "BUF"}}

    async def fake_espn(game_id, sport, **kwargs):
        return {"home_ml_odds": -150, "away_ml_odds": 130}

    monkeypatch.setattr(main.data, "get_game_summary", fake_summary)
    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", fake_espn)
    main.app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(main.app)
        r = client.post(
            "/games/401872994/predict",
            json={"prediction_type": "moneyline", "pick": "LAR", "confidence": 50, "wager_amount": 10,
                  "shown_odds": -150},
        )
    finally:
        main.app.dependency_overrides.pop(get_db, None)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["game_name"] == "Buffalo Bills at Los Angeles Rams"
    assert body["game_start_time"]
