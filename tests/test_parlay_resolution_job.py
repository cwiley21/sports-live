from tests._pgdb import pg_engine
import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

import main
from src.core import parlay
from src.core.parlay_resolution import resolve_parlay_predictions
from src.models import ParlayLeg, Prediction, User

NOW = datetime(2026, 1, 11, 6, 0, 0)
START = NOW - timedelta(hours=10)


def gm(hs=None, as_=None, state="post", name="STATUS_FINAL", **kw):
    g = {
        "status": {"state": state},
        "statusName": name,
        "homeTeam": {"abbreviation": "HOM", "score": hs},
        "awayTeam": {"abbreviation": "AWY", "score": as_},
    }
    g.update(kw)
    return g


class Env:
    def __init__(self):
        eng = pg_engine()

        self.f = sessionmaker(bind=eng, expire_on_commit=False)
        self.games = {}
        self.calls = []
        self.n = 0

    async def fetch(self, sport, gid):
        return self.games.get((sport, gid))

    def settle(self, db, owner, pred):
        self.calls.append(pred.id)

    def run(self, now=NOW):
        return asyncio.run(resolve_parlay_predictions(
            self.f, fetch_game_fn=self.fetch, settle_fn=self.settle, now=now))

    def parlay(self, legs, wager=100.0, start=START):
        """legs: dicts(sport, gid, market, pick, line, dec)."""
        db = self.f()
        self.n += 1
        user = User(username=f"u{self.n}", email=f"u{self.n}@x.com")
        db.add(user)
        pred = Prediction(prediction_type="parlay", sport="mixed", game_id="parlay",
                          game_name="P", pick=f"{len(legs)} legs", wager_amount=wager,
                          game_start_time=start, scoring_version=3,
                          created_at=start - timedelta(hours=2))
        pred.users.append(user)
        db.add(pred)
        db.flush()
        for lg in legs:
            db.add(ParlayLeg(
                prediction_id=pred.id, sport=lg.get("sport", "nfl"), game_id=lg["gid"],
                game_start_time=lg.get("start", start), market=lg["market"], pick=lg["pick"],
                line=lg.get("line"), odds_at_pick=-110, decimal_at_pick=lg.get("dec", 1.9),
                leg_status="pending"))
        db.commit()
        pid = pred.id
        db.close()
        return pid

    def pred(self, pid):
        db = self.f()
        p = db.get(Prediction, pid)
        db.expunge(p)
        db.close()
        return p

    def legs(self, pid):
        db = self.f()
        rows = db.query(ParlayLeg).filter_by(prediction_id=pid).order_by(ParlayLeg.id).all()
        db.close()
        return rows


@pytest.fixture
def env():
    return Env()


def L(gid, market="moneyline", pick="HOM", line=None, dec=2.0, **kw):
    return dict(gid=gid, market=market, pick=pick, line=line, dec=dec, **kw)


def test_all_won_settles_once_with_haircut(env):
    env.games[("nfl", "1")] = gm(30, 20)
    env.games[("nfl", "2")] = gm(24, 10)
    pid = env.parlay([
        L("1", "moneyline", "HOM", dec=1.6),
        L("1", "spread", "HOM", line=-3.0, dec=1.9),
        L("2", "moneyline", "HOM", dec=1.5),
    ])
    assert env.run() == 1
    D = parlay.combined_decimal([("nfl:1", 1.6), ("nfl:1", 1.9), ("nfl:2", 1.5)])
    p = env.pred(pid)
    assert p.is_correct is True
    assert p.points_awarded == parlay.profit_for(100.0, D)
    assert p.parlay_decimal_final == D
    assert p.resolved_at == NOW
    assert env.calls == [pid]
    assert D < 1.6 * 1.9 * 1.5  # haircut applied


def test_lost_leg_keeps_parlay_open_then_settles_loss(env):
    env.games[("nfl", "1")] = gm(10, 20)  # HOM ML loses
    env.games[("nfl", "2")] = gm(5, 3, state="in", name="STATUS_IN_PROGRESS")
    pid = env.parlay([L("1"), L("2")])
    assert env.run() == 0
    assert env.pred(pid).resolved_at is None
    legs = env.legs(pid)
    assert legs[0].leg_status == "lost" and legs[1].leg_status == "pending"
    assert (legs[0].home_score_final, legs[0].away_score_final) == (10, 20)
    assert env.calls == []

    env.games[("nfl", "2")] = gm(30, 3)
    assert env.run() == 1
    p = env.pred(pid)
    assert p.is_correct is False and p.points_awarded == -100
    assert env.calls == [pid]


def test_push_leg_drops_and_reprices(env):
    env.games[("nfl", "1")] = gm(23, 20)  # HOM -3 exactly: push
    env.games[("nfl", "2")] = gm(30, 10)
    env.games[("nfl", "3")] = gm(30, 10)
    pid = env.parlay([
        L("1", "spread", "HOM", line=-3.0, dec=1.9),
        L("2", dec=1.8),
        L("3", dec=2.2),
    ])
    assert env.run() == 1
    D = parlay.combined_decimal([("nfl:2", 1.8), ("nfl:3", 2.2)])
    p = env.pred(pid)
    assert p.is_correct is True
    assert p.points_awarded == parlay.profit_for(100.0, D)
    assert env.legs(pid)[0].leg_status == "push"


def test_two_pushes_leave_single_leg_paid_at_own_decimal(env):
    env.games[("nfl", "1")] = gm(23, 20)
    env.games[("nfl", "2")] = gm(20, 17)
    env.games[("nfl", "3")] = gm(30, 10)
    pid = env.parlay([
        L("1", "spread", "HOM", line=-3.0),
        L("2", "spread", "HOM", line=-3.0),
        L("3", dec=2.3),
    ])
    assert env.run() == 1
    p = env.pred(pid)
    assert p.parlay_decimal_final == 2.3
    assert p.points_awarded == parlay.profit_for(100.0, 2.3)


def test_all_push_or_void_refunds(env):
    env.games[("nfl", "1")] = gm(23, 20)
    env.games[("nfl", "2")] = gm(20, 17)
    pid = env.parlay([L("1", "spread", "HOM", line=-3.0), L("2", "spread", "HOM", line=-3.0)])
    assert env.run() == 1
    p = env.pred(pid)
    assert p.is_correct is None and p.points_awarded == 0
    assert p.resolved_at == NOW and p.void_reason


def test_postponed_leg_waits_24h_then_voids_and_is_written(env):
    env.games[("nfl", "1")] = gm(None, None, state="pre", name="STATUS_POSTPONED")
    env.games[("nfl", "2")] = gm(30, 10)
    pid = env.parlay([L("1"), L("2", dec=1.8)])
    assert env.run() == 0
    assert env.legs(pid)[0].leg_status == "pending"
    assert env.legs(pid)[1].leg_status == "won"

    later = START + timedelta(hours=25)
    assert env.run(later) == 1
    legs = env.legs(pid)
    assert legs[0].leg_status == "void" and legs[0].void_reason == "postponed"
    p = env.pred(pid)
    assert p.is_correct is True and p.points_awarded == parlay.profit_for(100.0, 1.8)


def test_mlb_tied_moneyline_voids_and_suspended_stays_pending(env):
    env.games[("mlb", "1")] = gm(4, 4)
    env.games[("mlb", "2")] = gm(1, 0, state="in", name="STATUS_SUSPENDED")
    env.games[("nfl", "3")] = gm(30, 10)
    pid = env.parlay([
        L("1", sport="mlb"), L("2", sport="mlb"), L("3", dec=1.8),
    ])
    assert env.run() == 0
    legs = env.legs(pid)
    assert legs[0].leg_status == "void" and legs[0].void_reason == "tie"
    assert legs[1].leg_status == "pending"
    assert legs[2].leg_status == "won"
    assert env.pred(pid).resolved_at is None


def test_idempotent_and_race_guard(env):
    env.games[("nfl", "1")] = gm(30, 20)
    env.games[("nfl", "2")] = gm(30, 20)
    pid = env.parlay([L("1"), L("2")])
    assert env.run() == 1
    assert env.run() == 0
    assert env.calls == [pid]

    pid2 = env.parlay([L("1"), L("2")])
    db = env.f()
    db.get(Prediction, pid2).resolved_at = NOW  # another worker already claimed it
    db.commit()
    db.close()
    assert env.run() == 0
    assert env.calls == [pid]
    assert env.pred(pid2).points_awarded in (None, 0)


def test_fresh_data_unavailable_waits_then_voids(env):
    pid = env.parlay([L("1"), L("2")])
    assert env.run() == 0
    assert [l.leg_status for l in env.legs(pid)] == ["pending", "pending"]
    assert env.run(START + timedelta(hours=25)) == 1
    legs = env.legs(pid)
    assert all(l.leg_status == "void" and l.void_reason == "box_unavailable" for l in legs)
    assert env.pred(pid).is_correct is None


def test_away_spread_with_home_perspective_line(env):
    # AWY +3 shown -> stored HOME -3. HOM wins by 2: away covers; HOM wins by 5: away loses.
    env.games[("nfl", "1")] = gm(22, 20)
    env.games[("nfl", "2")] = gm(25, 20)
    env.parlay([L("1", "spread", "AWY", line=-3.0), L("2", "spread", "AWY", line=-3.0)])
    env.run()
    legs = env.legs(1)
    assert legs[0].leg_status == "won"
    assert legs[1].leg_status == "lost"


def test_admin_trigger_counts_parlay_separately(env, monkeypatch):
    from fastapi.testclient import TestClient
    import src.core.database as dbmod

    monkeypatch.setattr(dbmod, "SessionLocal", env.f)
    db = env.f()
    db.add(Prediction(prediction_type="moneyline", sport="nfl", game_id="9", game_name="x",
                      pick="HOM", wager_amount=10, game_start_time=START))
    db.commit()
    db.close()
    env.parlay([L("1"), L("2")])

    async def zero():
        return 0

    async def zero_resolve(*a, **k):
        return 0

    async def one():
        return 1

    monkeypatch.setattr(main, "_resolve_predictions", zero_resolve)
    monkeypatch.setattr(main, "_run_sgp_resolution", zero)
    monkeypatch.setattr(main, "_run_parlay_resolution", one)
    body = TestClient(main.app).post(
        "/admin/resolve-predictions", headers={"X-Requested-With": "nfl-live"}).json()
    # one straight + one parlay: the parlay is not double-counted as a straight pick
    assert body["unresolved_before"] == 2
    assert body["parlay_resolved"] == 1
    assert "sgp_resolved_this_run" in body


def test_register_parlay_job_options():
    class S:
        def add_job(self, fn, trigger, **kw):
            self.args = (fn, trigger, kw)

    s = S()
    main._register_parlay_job(s)
    assert s.args[2]["max_instances"] == 1 and s.args[2]["minutes"] == 15
    assert s.args[0] is main._run_parlay_resolution
