"""Settlement claims: concurrent resolvers must never settle one prediction twice.

Two real connections on the shared PostgreSQL database; a barrier forces both workers to
have loaded the same unresolved row before either claims it.
"""
import asyncio
import threading
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event

import main
from src.core import sgp_resolution
from src.core.sgp_resolution import resolve_sgp_predictions
from src.ingest.parse_util import fold_name
from src.models import Game, Player, PlayerGameStat, PlayerProp, Prediction, SGPPick, User
from tests._pgdb import file_engine, session_factory

NOW = datetime(2026, 10, 12, 12, 0, 0)


def _run_two(fn):
    """Run fn() in two threads at once; return their results (exceptions re-raised)."""
    results, errors = [None, None], []

    def go(i):
        try:
            results[i] = fn()
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(2)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert not errors, errors
    return results


# --------------------------------------------------------------------------- straight picks

@pytest.fixture
def straight(tmp_path, monkeypatch):
    factory = session_factory(file_engine(tmp_path))
    barrier = threading.Barrier(2, timeout=20)
    state = {"game": {
        "status": {"state": "post"},
        "homeTeam": {"abbreviation": "HOM", "score": 24},
        "awayTeam": {"abbreviation": "AWY", "score": 20},
    }, "barrier": True}

    async def fake_summary(game_id, **kwargs):
        if state["barrier"]:
            barrier.wait()  # both runs have loaded `unresolved` before either claims
        return state["game"]

    monkeypatch.setattr(main.data, "get_game_summary", fake_summary)
    return factory, state


def _seed_straight(factory, ptype="moneyline", pick="HOM", wager=100.0, mult=2.5):
    db = factory()
    user = User(username="racer", email="racer@example.com")
    db.add(user)
    db.commit()
    pred = Prediction(
        game_id="g1", sport="nfl", game_name="A @ B", prediction_type=ptype, pick=pick,
        wager_amount=wager, payout_multiplier=mult,
        game_start_time=NOW - timedelta(hours=6), created_at=NOW - timedelta(hours=7),
    )
    pred.users.append(user)
    db.add(pred)
    db.commit()
    ids = (pred.id, user.id)
    db.close()
    return ids


def _balance(factory, uid):
    db = factory()
    user = db.get(User, uid)
    br = main.get_or_create_bankroll(db, user, as_of=NOW - timedelta(hours=7))
    out = (br.running_balance, br.current_balance)
    db.close()
    return out


def _run_straight(factory):
    return asyncio.run(main._resolve_predictions(session_factory=factory, now=NOW))


def test_straight_pick_settled_once_under_race(straight):
    factory, _ = straight
    pid, uid = _seed_straight(factory)
    results = _run_two(lambda: _run_straight(factory))
    assert sorted(results) == [0, 1]
    db = factory()
    pred = db.get(Prediction, pid)
    assert pred.is_correct is True and pred.points_awarded == 250
    db.close()
    assert _balance(factory, uid) == (250, 1250)


def test_straight_pick_outcome_unchanged(straight):
    factory, state = straight
    state["barrier"] = False
    win, uw = _seed_straight(factory)
    assert _run_straight(factory) == 1
    db = factory()
    pred = db.get(Prediction, win)
    assert (pred.is_correct, pred.points_awarded) == (True, 250)
    db.close()
    assert _balance(factory, uw) == (250, 1250)
    assert _run_straight(factory) == 0  # idempotent
    assert _balance(factory, uw) == (250, 1250)

    state["game"]["homeTeam"]["score"] = 10  # a loss for a fresh pick
    db = factory()
    user = db.get(User, uw)
    lost = Prediction(
        game_id="g2", sport="nfl", game_name="C @ D", prediction_type="moneyline", pick="HOM",
        wager_amount=100.0, payout_multiplier=2.5,
        game_start_time=NOW - timedelta(hours=6), created_at=NOW - timedelta(hours=7),
    )
    lost.users.append(user)
    db.add(lost)
    db.commit()
    lid = lost.id
    db.close()
    assert _run_straight(factory) == 1
    db = factory()
    pred = db.get(Prediction, lid)
    assert (pred.is_correct, pred.points_awarded) == (False, -100)
    db.close()
    assert _balance(factory, uw) == (150, 1150)


def test_bankroll_failure_rolls_back_claim(straight, monkeypatch):
    factory, state = straight
    state["barrier"] = False
    pid, uid = _seed_straight(factory)

    def boom(db, owner, pred):
        raise RuntimeError("bankroll down")

    monkeypatch.setattr(main, "_settle_into_bankroll", boom)
    with pytest.raises(RuntimeError):
        _run_straight(factory)
    db = factory()
    pred = db.get(Prediction, pid)
    assert pred.is_correct is None and not pred.points_awarded
    db.close()
    monkeypatch.undo()
    monkeypatch.setattr(main.data, "get_game_summary", _const(state["game"]))
    assert _run_straight(factory) == 1  # retried on the next run
    assert _balance(factory, uid) == (250, 1250)


def test_bankroll_row_creation_does_not_commit_claim(straight, monkeypatch):
    """MD-01: creating the placed-week bankroll row must not commit the claim on its own."""
    factory, state = straight
    state["barrier"] = False
    pid, uid = _seed_straight(factory)  # no bankroll row yet: settlement creates it
    real = main._settle_into_bankroll

    def settle_then_fail(db, owner, pred):
        real(db, owner, pred)
        raise RuntimeError("commit would fail here")

    monkeypatch.setattr(main, "_settle_into_bankroll", settle_then_fail)
    with pytest.raises(RuntimeError):
        _run_straight(factory)
    db = factory()
    pred = db.get(Prediction, pid)
    assert pred.is_correct is None and not pred.points_awarded
    from src.models import BettingBankroll
    assert db.query(BettingBankroll).filter(BettingBankroll.user_id == uid).count() == 0
    db.close()
    monkeypatch.setattr(main, "_settle_into_bankroll", real)
    assert _run_straight(factory) == 1
    assert _balance(factory, uid) == (250, 1250)


def _const(game):
    async def fake(game_id, **kwargs):
        return game

    return fake


# --------------------------------------------------------------------------- SGP

T = datetime(2026, 1, 10, 20, 0, 0)
_SGP_GATES = []


@pytest.fixture(autouse=True)
def _remove_sgp_gates():
    yield
    # An engine now outlives each test. Its race barrier must not survive into
    # the next test (dispose() replaces the pool, but retains engine listeners).
    for engine, gate in _SGP_GATES:
        event.remove(engine, "before_cursor_execute", gate)
    _SGP_GATES.clear()


class SgpRace:
    def __init__(self, tmp_path):
        self.engine = file_engine(tmp_path)
        self.f = session_factory(self.engine)
        self.calls = []
        self.lock = threading.Lock()
        self.barrier = threading.Barrier(2, timeout=20)
        self.waited = threading.local()

        @event.listens_for(self.engine, "before_cursor_execute")
        def _gate(conn, cursor, statement, parameters, context, executemany):
            # Both workers have loaded the prediction before either reaches the game lookup.
            if statement.lstrip().upper().startswith("SELECT") and "FROM games" in statement \
                    and not getattr(self.waited, "done", False):
                self.waited.done = True
                self.barrier.wait()
        _SGP_GATES.append((self.engine, _gate))

    def settle(self, db, owner, pred):
        with self.lock:
            self.calls.append(pred.id)

    def seed(self, state="post", box=True):
        db = self.f()
        g = Game(espn_id="g1", sport="nba", state=state, game_date=T,
                 box_ingested_at=(T + timedelta(hours=5)) if box else None)
        db.add(g)
        p = Player(espn_id="77", sport="nba", name="Hoop Star", search_name=fold_name("Hoop Star"))
        db.add(p)
        db.commit()
        db.add(PlayerGameStat(player_id=p.id, game_id=g.id, sport="nba", did_not_play=False, pts=20))
        user = User(username="s1", email="s1@x.com")
        db.add(user)
        pred = Prediction(game_id="g1", sport="nba", game_name="A @ B", prediction_type="sgp",
                          pick="sgp", play_type="power", wager_amount=100.0, game_start_time=T,
                          created_at=T - timedelta(hours=2), scoring_version=2)
        pred.users.append(user)
        db.add(pred)
        db.flush()
        for k in range(3):
            prop = PlayerProp(game_id="g1", sport="nba", player_id="77", player_name="Hoop Star",
                              team="X", stat_type="player_points", line=10)
            db.add(prop)
            db.flush()
            db.add(SGPPick(prediction_id=pred.id, player_prop_id=prop.id, pick="more",
                           stat_type="player_points", line=10, player_name="Hoop Star",
                           player_espn_id="77", leg_status="pending"))
        db.commit()
        pid = pred.id
        db.close()
        return pid

    def run(self, now):
        return asyncio.run(resolve_sgp_predictions(self.f, now=now, settle_fn=self.settle))

    def pred(self, pid):
        db = self.f()
        p = db.get(Prediction, pid)
        out = (p.resolved_at, p.points_awarded, p.is_correct, p.void_reason)
        db.close()
        return out


def test_sgp_settled_once_under_race(tmp_path):
    r = SgpRace(tmp_path)
    pid = r.seed()
    results = _run_two(lambda: r.run(T + timedelta(hours=6)))
    assert sorted(results) == [0, 1]
    assert r.calls == [pid]
    resolved_at, points, correct, _ = r.pred(pid)
    assert resolved_at is not None and points > 0 and correct is True


@pytest.mark.parametrize("state", ["postponed", "canceled"])
def test_sgp_void_claimed_once(tmp_path, state):
    r = SgpRace(tmp_path)
    pid = r.seed(state=state)
    results = _run_two(lambda: r.run(T + timedelta(hours=6)))
    assert sorted(results) == [0, 1]
    assert r.calls == []
    resolved_at, points, correct, reason = r.pred(pid)
    assert resolved_at is not None and points == 0 and correct is None and reason == state


def test_sgp_outcome_unchanged(tmp_path):
    r = SgpRace(tmp_path)
    r.barrier = threading.Barrier(1, timeout=5)  # single run: gate is a no-op
    pid = r.seed()
    assert r.run(T + timedelta(hours=6)) == 1
    resolved_at, points, correct, reason = r.pred(pid)
    assert (points, correct, reason) == (400, True, None)
    assert r.calls == [pid]
    assert r.run(T + timedelta(hours=7)) == 0
    assert r.calls == [pid]


def test_sgp_claim_helper_is_single_winner(tmp_path):
    r = SgpRace(tmp_path)
    pid = r.seed()
    a, b = r.f(), r.f()
    assert sgp_resolution._claim_entry(a, pid, T) is True
    a.commit()
    assert sgp_resolution._claim_entry(b, pid, T) is False
    b.rollback()
    a.close()
    b.close()
