from tests._pgdb import pg_engine
import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

import main
from src.models import User, Prediction, GameOdds

NOW = datetime(2026, 10, 12, 12, 0, 0)


@pytest.fixture
def env(monkeypatch):
    engine = pg_engine()

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    # Keep one session open for assertions; job sessions close their own.
    state = {"game": None, "calls": 0}

    async def fake_summary(game_id, **kwargs):
        state["calls"] += 1
        assert kwargs.get("require_fresh") is True
        if isinstance(state["game"], Exception):
            raise state["game"]
        return state["game"]

    monkeypatch.setattr(main.data, "get_game_summary", fake_summary)
    return factory, state


def _game(state_, home=24, away=20):
    return {
        "status": {"state": state_},
        "homeTeam": {"abbreviation": "HOM", "score": home},
        "awayTeam": {"abbreviation": "AWY", "score": away},
    }


def _seed(factory, ptype="moneyline", pick="HOM", wager=100.0, mult=2.5, age_hours=6):
    db = factory()
    n = db.query(User).count()
    user = User(username=f"u{n}", email=f"u{n}@example.com")
    db.add(user)
    db.commit()
    created = NOW - timedelta(hours=age_hours + 1)
    pred = Prediction(
        game_id="g1", sport="nfl", game_name="A @ B", prediction_type=ptype, pick=pick,
        wager_amount=wager, payout_multiplier=mult,
        game_start_time=NOW - timedelta(hours=age_hours), created_at=created,
    )
    pred.users.append(user)
    db.add(pred)
    db.commit()
    ids = (pred.id, user.id)
    db.close()
    return ids


def _run(factory):
    return asyncio.run(main._resolve_predictions(session_factory=factory, now=NOW))


def _bankroll(factory, user_id):
    db = factory()
    user = db.get(User, user_id)
    br = main.get_or_create_bankroll(db, user, as_of=NOW - timedelta(hours=7))
    out = (br.running_balance, br.current_balance)
    db.close()
    return out


def test_win_awards_profit_and_updates_bankroll_idempotently(env):
    factory, st = env
    st["game"] = _game("post")
    pid, uid = _seed(factory)
    assert _run(factory) == 1
    db = factory()
    pred = db.get(Prediction, pid)
    assert pred.is_correct is True and pred.points_awarded == 250
    db.close()
    assert _bankroll(factory, uid) == (250, 1250)
    assert _run(factory) == 0
    assert _bankroll(factory, uid) == (250, 1250)


def test_loss_deducts_wager(env):
    factory, st = env
    st["game"] = _game("post", home=10, away=20)
    pid, uid = _seed(factory)
    _run(factory)
    db = factory()
    pred = db.get(Prediction, pid)
    assert pred.is_correct is False and pred.points_awarded == -100
    db.close()
    assert _bankroll(factory, uid) == (-100, 900)


def test_not_final_void_and_stale_are_untouched(env):
    factory, st = env
    pid, uid = _seed(factory)
    st["game"] = _game("in")
    assert _run(factory) == 0
    st["game"] = RuntimeError("stale")
    assert _run(factory) == 0
    # Void window: 30h after kickoff and still not final
    pid2, _ = _seed(factory, age_hours=30)
    st["game"] = _game("in")
    assert _run(factory) == 0
    db = factory()
    assert db.get(Prediction, pid).is_correct is None
    assert db.get(Prediction, pid2).is_correct is None
    assert db.get(Prediction, pid2).points_awarded in (0, None)
    db.close()


def test_sgp_never_touched(env):
    factory, st = env
    st["game"] = _game("post")
    pid, _ = _seed(factory, ptype="sgp")
    assert _run(factory) == 0
    assert st["calls"] == 0
    db = factory()
    assert db.get(Prediction, pid).is_correct is None
    db.close()


def test_no_transaction_open_across_espn_await(env, monkeypatch):
    """The 60s idle_in_transaction_session_timeout kills sessions that sit idle in a
    transaction, so the job must not hold one while awaiting ESPN (WR-01)."""
    factory, st = env
    sessions = []

    def tracking_factory():
        s = factory()
        sessions.append(s)
        return s

    seen = []

    async def fake_summary(game_id, **kwargs):
        seen.append([s.in_transaction() for s in sessions])
        return _game("post")

    monkeypatch.setattr(main.data, "get_game_summary", fake_summary)
    _seed(factory)
    _seed(factory)
    assert asyncio.run(main._resolve_predictions(session_factory=tracking_factory, now=NOW)) == 2
    assert len(seen) == 2
    assert all(flags and not any(flags) for flags in seen)


def test_operational_error_on_one_pick_does_not_abort_job(env, monkeypatch):
    from sqlalchemy.exc import OperationalError

    factory, st = env
    st["game"] = _game("post")
    first, _ = _seed(factory)
    second, _ = _seed(factory)
    real = main._settle_fetched_prediction

    def flaky(db, pred_id, game, now):
        if pred_id == first:
            raise OperationalError("SELECT 1", {}, Exception("terminating connection"))
        return real(db, pred_id, game, now)

    monkeypatch.setattr(main, "_settle_fetched_prediction", flaky)
    assert _run(factory) == 1
    db = factory()
    assert db.get(Prediction, first).is_correct is None
    assert db.get(Prediction, second).is_correct is True
    db.close()
