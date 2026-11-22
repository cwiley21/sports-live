from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from tests._pgdb import pg_engine

import main
from src.core.database import get_db
from src.models import Prediction, User

WEEK_N = datetime(2026, 10, 7, 12, 0, 0)


def _setup():
    engine = pg_engine()

    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()
    user = User(username="u", email="u@example.com")
    db.add(user)
    db.commit()
    return Session, db, user


def _pick(db, user, sport, ptype, correct, points, game_id="g1", created=WEEK_N):
    p = Prediction(
        game_id=game_id, sport=sport, game_name="A @ B", prediction_type=ptype, pick="HOM",
        wager_amount=100.0, payout_multiplier=1.0, created_at=created,
        is_correct=correct, points_awarded=points,
    )
    p.users.append(user)
    db.add(p)
    db.commit()
    return p


def test_build_my_stats_aggregates_resolved_only():
    _, db, user = _setup()
    main.get_or_create_bankroll(db, user, as_of=WEEK_N - timedelta(days=7))
    main.get_or_create_bankroll(db, user, as_of=WEEK_N)
    _pick(db, user, "nfl", "moneyline", True, 250)
    _pick(db, user, "nba", "moneyline", False, -100)
    _pick(db, user, "nba", "spread", True, 90)
    _pick(db, user, "nfl", "spread", False, -50)
    _pick(db, user, "nfl", "over_under", None, 0)  # unresolved: excluded

    stats = main._build_my_stats(db, user)
    by = {b.type: b for b in stats.by_type}
    assert (by["moneyline"].wins, by["moneyline"].losses, by["moneyline"].net_points) == (1, 1, 150)
    assert (by["spread"].wins, by["spread"].losses, by["spread"].net_points) == (1, 1, 40)
    assert (by["over_under"].wins, by["over_under"].losses, by["over_under"].net_points) == (0, 0, 0)
    assert "sgp" not in by

    keys = [(w.season, w.week) for w in stats.weekly]
    assert keys == sorted(keys)
    assert len(keys) >= 2
    assert stats.weekly[-1].balance == stats.current_balance
    assert stats.weekly[0].week_start  # ISO date string


def test_sgp_included_only_when_resolved():
    _, db, user = _setup()
    main.get_or_create_bankroll(db, user, as_of=WEEK_N)
    for play, correct, pts in (
        ("flex", True, 100),       # resolved Flex win
        ("power", False, -100),    # resolved Power loss
        ("flex", False, -60),      # 0.4x Flex: counted as a loss with negative net
        ("flex", None, 0),         # refunded / unresolved: excluded
        ("power", None, 0),
    ):
        _pick(db, user, "nfl", "sgp", correct, pts).play_type = play
    db.commit()
    stats = main._build_my_stats(db, user)
    by = {b.type: b for b in stats.by_type}
    assert "sgp" not in by
    assert (by["sgp_flex"].wins, by["sgp_flex"].losses, by["sgp_flex"].net_points) == (1, 1, 40)
    assert (by["sgp_power"].wins, by["sgp_power"].losses, by["sgp_power"].net_points) == (0, 1, -100)


def test_routes_my_stats_and_my_predictions_all_sports_with_game_filter():
    Session, db, _ = _setup()
    user = main.get_or_create_dev_user(db)  # routes fall back to the dev user without a token
    _pick(db, user, "nfl", "moneyline", True, 10, game_id="g1", created=WEEK_N)
    _pick(db, user, "nba", "spread", False, -5, game_id="g2", created=WEEK_N + timedelta(hours=1))

    def override_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    main.app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(main.app)
        stats = client.get("/my-stats")
        assert stats.status_code == 200, stats.text
        body = stats.json()
        assert {"current_balance", "weekly", "by_type"} <= set(body)

        allp = client.get("/my-predictions").json()["predictions"]
        assert [p["game_id"] for p in allp] == ["g2", "g1"]  # newest first, both sports
        assert {p["sport"] for p in allp} == {"nfl", "nba"}

        one = client.get("/my-predictions", params={"game_id": "g1"}).json()["predictions"]
        assert [p["game_id"] for p in one] == ["g1"]

        assert client.get("/nba/bankroll").status_code == 404
    finally:
        main.app.dependency_overrides.pop(get_db, None)
