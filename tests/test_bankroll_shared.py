from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

import main
from src.models import BettingBankroll, Prediction, User
from tests._pgdb import pg_engine

WEEK_N = datetime(2026, 10, 7, 12, 0, 0)  # ISO week 41
WEEK_N1 = WEEK_N + timedelta(days=7)
WEEK_P = WEEK_N - timedelta(days=7)


def _db():
    engine = pg_engine()
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    user = User(username="u", email="u@example.com")
    db.add(user)
    db.commit()
    return engine, db, user


def test_single_row_regardless_of_sport():
    _, db, user = _db()
    main._enforce_bankroll_or_raise(db, user)
    main._enforce_bankroll_or_raise(db, user)
    rows = db.query(BettingBankroll).filter_by(user_id=user.id).all()
    assert len(rows) == 1
    assert rows[0].sport == main.SHARED_BANKROLL == "all"


def _pred(db, user, points):
    pred = Prediction(
        game_id="g", sport="nba", game_name="A @ B", prediction_type="moneyline",
        pick="HOM", wager_amount=100.0, payout_multiplier=1.0, created_at=WEEK_N,
        points_awarded=points,
    )
    pred.users.append(user)
    db.add(pred)
    db.commit()
    return pred


def test_b1_settle_propagates_to_later_weeks_win_and_loss():
    _, db, user = _db()
    wk_n = main.get_or_create_bankroll(db, user, as_of=WEEK_N)
    wk_n1 = main.get_or_create_bankroll(db, user, as_of=WEEK_N1)
    assert (wk_n1.running_balance, wk_n1.current_balance) == (1000, 2000)

    main._settle_into_bankroll(db, user, _pred(db, user, 500))
    db.commit()
    db.refresh(wk_n)
    db.refresh(wk_n1)
    assert (wk_n.running_balance, wk_n.current_balance) == (500, 1500)
    assert (wk_n1.running_balance, wk_n1.current_balance) == (1500, 2500)

    main._settle_into_bankroll(db, user, _pred(db, user, -100))
    db.commit()
    db.refresh(wk_n)
    db.refresh(wk_n1)
    assert wk_n.current_balance == 1400
    assert wk_n1.current_balance == 2400


def test_b1_does_not_touch_earlier_weeks():
    _, db, user = _db()
    earlier = main.get_or_create_bankroll(db, user, as_of=WEEK_P)
    main.get_or_create_bankroll(db, user, as_of=WEEK_N)
    main._settle_into_bankroll(db, user, _pred(db, user, 500))
    db.commit()
    db.refresh(earlier)
    assert earlier.current_balance == 1000


def test_b2_past_week_does_not_copy_later_balance():
    _, db, user = _db()
    later = main.get_or_create_bankroll(db, user, as_of=WEEK_N1)
    later.running_balance = 777
    later.current_balance = 1777
    db.commit()
    past = main.get_or_create_bankroll(db, user, as_of=WEEK_P)
    assert past.running_balance == 0
    assert past.current_balance == 1000


def test_startup_guard_preserves_bankroll_rows_idempotently(monkeypatch):
    """Startup validates the migrated schema; repairs belong to copy preflight."""
    from src.core import database

    engine = pg_engine()
    monkeypatch.setattr(database, "engine", engine)
    database.init_db()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (id, username, email) VALUES (1, 'u', 'u@e.com')"))
        for i, sport in enumerate(["nfl", "nba", "all"]):
            conn.execute(text(
                "INSERT INTO betting_bankroll (user_id, sport, week, season) VALUES (1, :s, :w, 2026)"
            ), {"s": sport, "w": i + 1})
    database.init_db()
    database.init_db()
    with engine.begin() as conn:
        sports = [r[0] for r in conn.execute(text("SELECT sport FROM betting_bankroll"))]
    assert sorted(sports) == ["all", "nba", "nfl"]
