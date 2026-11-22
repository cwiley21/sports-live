import asyncio
from datetime import datetime, timedelta

from tests._pgdb import pg_engine

import pytest
from sqlalchemy.orm import sessionmaker

import main
from src.models import Game, GameOdds, Prediction, User

T = datetime(2026, 7, 1, 18, 0, 0)  # original scheduled first pitch


def at(hours):
    return T + timedelta(hours=hours)


@pytest.fixture
def env(monkeypatch):
    engine = pg_engine()

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    state = {"games": {}}

    async def fake_summary(game_id, **kwargs):
        assert kwargs.get("require_fresh") is True
        return state["games"].get(game_id)

    monkeypatch.setattr(main.mlb_data, "get_game_summary", fake_summary)
    monkeypatch.setattr(main.nba_data, "get_game_summary", fake_summary)
    return factory, state


def game(status="STATUS_FINAL", state_="post", home=5, away=3, suspended=False, start=None):
    g = {
        "status": {"state": state_},
        "statusName": status,
        "homeTeam": {"abbreviation": "HOM", "score": home},
        "awayTeam": {"abbreviation": "AWY", "score": away},
        "startTime": (start or T).isoformat(),
    }
    if suspended is not None:
        g["wasSuspended"] = suspended
    return g


def seed(factory, gid="g1", ptype="moneyline", pick="HOM", sport="mlb", mult=1.0, wager=100.0,
         line_spread=None, line_total=None):
    db = factory()
    n = db.query(User).count()
    user = User(username=f"u{n}", email=f"u{n}@example.com")
    db.add(user)
    db.commit()
    pred = Prediction(
        game_id=gid, sport=sport, game_name="A @ B", prediction_type=ptype, pick=pick,
        wager_amount=wager, payout_multiplier=mult, game_start_time=T,
        created_at=T - timedelta(hours=1), line_spread=line_spread, line_total=line_total,
    )
    pred.users.append(user)
    db.add(pred)
    db.commit()
    out = (pred.id, user.id)
    db.close()
    return out


def odds(factory, gid="g1", sport="mlb", spread=None, total=None):
    db = factory()
    db.add(GameOdds(game_id=gid, sport=sport, spread=spread, total=total))
    db.commit()
    db.close()


def run(factory, now):
    return asyncio.run(main._resolve_predictions(session_factory=factory, now=now))


def pred_of(factory, pid):
    db = factory()
    p = db.get(Prediction, pid)
    out = (p.is_correct, p.points_awarded)
    db.close()
    return out


def bank(factory, uid):
    db = factory()
    br = main.get_or_create_bankroll(db, db.get(User, uid), as_of=T - timedelta(hours=1))
    out = br.current_balance
    db.close()
    return out


def test_final_win_and_loss_settle_bankroll(env):
    f, st = env
    st["games"]["g1"] = game(home=5, away=3)
    w, uw = seed(f, pick="HOM", mult=0.5)
    l, ul = seed(f, pick="AWY")
    assert run(f, at(5)) == 2
    assert pred_of(f, w) == (True, 50)
    assert pred_of(f, l) == (False, -100)
    assert bank(f, uw) == 1050 and bank(f, ul) == 900


def test_run_line_nonstandard_and_push_is_loss(env):
    f, st = env
    st["games"]["g1"] = game(home=5, away=3)  # home wins by 2
    a, _ = seed(f, ptype="spread", pick="HOM", line_spread=-1.5)  # covers
    b, _ = seed(f, ptype="spread", pick="HOM", line_spread=-2.0)  # push -> loss
    c, _ = seed(f, ptype="spread", pick="AWY", line_spread=-2.5)  # away +2.5 covers
    d, _ = seed(f, ptype="spread", pick="AWY", line_spread=-1.5)  # away +1.5 loses
    run(f, at(5))
    assert pred_of(f, a)[0] is True
    assert pred_of(f, b)[0] is False
    assert pred_of(f, c)[0] is True
    assert pred_of(f, d)[0] is False


def test_over_under_push_is_loss(env):
    f, st = env
    st["games"]["g1"] = game(home=5, away=3)  # total 8
    o, _ = seed(f, ptype="over_under", pick="OVER", line_total=8.0)
    u, _ = seed(f, ptype="over_under", pick="UNDER", line_total=8.0)
    o2, _ = seed(f, ptype="over_under", pick="OVER", line_total=7.5)
    run(f, at(5))
    assert pred_of(f, o)[0] is False and pred_of(f, u)[0] is False
    assert pred_of(f, o2)[0] is True


def test_tied_final_voids_moneyline_only(env):
    f, st = env
    st["games"]["g1"] = game(home=4, away=4)
    m, um = seed(f, ptype="moneyline", pick="HOM")
    s, _ = seed(f, ptype="spread", pick="HOM", line_spread=-0.5)
    o, _ = seed(f, ptype="over_under", pick="UNDER", line_total=9.5)
    assert run(f, at(5)) == 2
    assert pred_of(f, m) == (None, 0)
    assert bank(f, um) == 1000
    assert pred_of(f, s)[0] is False
    assert pred_of(f, o)[0] is True


@pytest.mark.parametrize("status,hours", [("STATUS_POSTPONED", 5), ("STATUS_SUSPENDED", 10)])
def test_post_state_non_final_never_settles(env, status, hours):
    f, st = env
    st["games"]["g1"] = game(status=status, state_="post", suspended=False)
    pid, uid = seed(f)
    assert run(f, at(hours)) == 0
    assert pred_of(f, pid) == (None, 0) and bank(f, uid) == 1000


def test_unknown_non_final_post_status_untouched(env):
    f, st = env
    st["games"]["g1"] = game(status="STATUS_WEIRD", state_="post")
    pid, _ = seed(f)
    assert run(f, at(6)) == 0
    assert pred_of(f, pid) == (None, 0)


def test_suspended_not_final_at_73h_untouched(env):
    f, st = env
    st["games"]["g1"] = game(status="STATUS_SUSPENDED", state_="in", suspended=True)
    pid, uid = seed(f)
    assert run(f, at(73)) == 0
    assert pred_of(f, pid) == (None, 0) and bank(f, uid) == 1000


def test_suspended_final_after_window_is_void(env):
    f, st = env
    st["games"]["g1"] = game(status="STATUS_FINAL", suspended=True)
    pid, uid = seed(f)
    assert run(f, at(80)) == 0
    assert pred_of(f, pid) == (None, 0) and bank(f, uid) == 1000


def test_suspended_final_inside_window_settles(env):
    f, st = env
    st["games"]["g1"] = game(status="STATUS_FINAL", suspended=True, home=6, away=2)
    pid, uid = seed(f, mult=1.0)
    assert run(f, at(30)) == 1
    assert pred_of(f, pid) == (True, 100) and bank(f, uid) == 1100


def test_suspended_in_progress_at_30h_stays_open(env):
    f, st = env
    st["games"]["g1"] = game(status="STATUS_SUSPENDED", state_="in", suspended=True)
    pid, _ = seed(f)
    assert run(f, at(30)) == 0
    assert pred_of(f, pid) == (None, 0)


def test_postponed_at_80h_untouched(env):
    f, st = env
    st["games"]["g1"] = game(status="STATUS_POSTPONED", state_="post", suspended=False)
    pid, uid = seed(f)
    assert run(f, at(80)) == 0
    assert pred_of(f, pid) == (None, 0) and bank(f, uid) == 1000


def test_mlb_line_snapshot_beats_refreshed_odds(env):
    f, st = env
    st["games"]["g1"] = game(home=5, away=3)  # home by 2, total 8
    odds(f, spread=-2.5, total=9.5)  # refreshed after the pick
    s, _ = seed(f, ptype="spread", pick="HOM", line_spread=-1.5)  # covers at -1.5, not at -2.5
    t, _ = seed(f, ptype="over_under", pick="OVER", line_total=7.5)  # wins at 7.5, loses at 9.5
    run(f, at(5))
    assert pred_of(f, s)[0] is True
    assert pred_of(f, t)[0] is True


def test_legacy_null_snapshot_falls_back_to_current_odds(env):
    f, st = env
    st["games"]["g1"] = game(home=5, away=3)
    odds(f, spread=-1.5, total=9.5)
    s, _ = seed(f, ptype="spread", pick="HOM")
    t, _ = seed(f, ptype="over_under", pick="OVER")
    run(f, at(5))
    assert pred_of(f, s)[0] is True
    assert pred_of(f, t)[0] is False


def test_nba_snapshot_and_legacy(env):
    f, st = env
    st["games"]["n1"] = {
        "status": {"state": "post"},
        "homeTeam": {"abbreviation": "HOM", "score": 100},
        "awayTeam": {"abbreviation": "AWY", "score": 98},
    }
    odds(f, gid="n1", sport="nba", spread=-5.5, total=190.0)
    snap, _ = seed(f, gid="n1", sport="nba", ptype="spread", pick="HOM", line_spread=-1.5)
    legacy, _ = seed(f, gid="n1", sport="nba", ptype="spread", pick="HOM")
    run(f, at(5))
    assert pred_of(f, snap)[0] is True      # 2 - 1.5 > 0
    assert pred_of(f, legacy)[0] is False   # 2 - 5.5 < 0


def _flag_suspended(f, gid="g1"):
    db = f()
    db.add(Game(espn_id=gid, sport="mlb", was_suspended=1))
    db.commit()
    db.close()


def test_row_flag_fallback_non_final_untouched(env):
    f, st = env
    st["games"]["g1"] = game(status="STATUS_DELAYED", state_="in", suspended=None)
    _flag_suspended(f)
    pid, _ = seed(f)
    assert run(f, at(30)) == 0
    assert pred_of(f, pid) == (None, 0)


def test_row_flag_fallback_final_after_window_void(env):
    f, st = env
    st["games"]["g1"] = game(status="STATUS_FINAL", suspended=None)
    _flag_suspended(f)
    pid, _ = seed(f)
    assert run(f, at(73)) == 0
    assert pred_of(f, pid) == (None, 0)


def test_no_row_flag_final_at_30h_settles(env):
    f, st = env
    st["games"]["g1"] = game(status="STATUS_FINAL", suspended=None)
    pid, _ = seed(f)
    assert run(f, at(30)) == 1
    assert pred_of(f, pid)[0] is True


@pytest.mark.parametrize("state_,status", [
    ("pre", "STATUS_POSTPONED"), ("post", "STATUS_POSTPONED"), ("pre", "STATUS_SCHEDULED"),
])
def test_rescheduled_stays_null_inside_and_void_after(env, state_, status):
    f, st = env
    st["games"]["g1"] = game(status=status, state_=state_, suspended=False, start=T + timedelta(days=5))
    pid, uid = seed(f)
    assert run(f, at(30)) == 0
    assert pred_of(f, pid) == (None, 0) and bank(f, uid) == 1000
    assert run(f, at(80)) == 0
    assert pred_of(f, pid) == (None, 0) and bank(f, uid) == 1000
    assert run(f, at(80)) == 0
    assert pred_of(f, pid) == (None, 0) and bank(f, uid) == 1000


def test_doubleheader_resolves_independently(env):
    f, st = env
    st["games"]["g1"] = game(home=5, away=3)
    st["games"]["g2"] = game(status="STATUS_SCHEDULED", state_="pre", start=T + timedelta(hours=4))
    a, _ = seed(f, gid="g1")
    b, _ = seed(f, gid="g2")
    assert run(f, at(5)) == 1
    assert pred_of(f, a)[0] is True
    assert pred_of(f, b) == (None, 0)


def test_unknown_sport_skipped(env):
    f, st = env
    st["games"]["g1"] = game()
    pid, uid = seed(f, sport="hockey")
    assert run(f, at(5)) == 0
    assert pred_of(f, pid) == (None, 0) and bank(f, uid) == 1000
