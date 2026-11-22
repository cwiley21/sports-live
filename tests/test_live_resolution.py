"""Live straight picks settle on the FULL-GAME final score against the stored home-perspective
line (D-08). Placement goes through the route; settlement through main._resolve_predictions.
"""
import asyncio
from datetime import datetime, timedelta

import pytest

import main
from src.models import Prediction
from tests.test_live_routes import (  # noqa: F401
    KICKOFF, env, live_body, make_game, make_quote, post, put, rows, err,
)

LATER = KICKOFF + timedelta(hours=6)  # past the 4 h buffer measured from kickoff


def _final(home, away):
    g = make_game(state="post")
    g["homeTeam"]["score"] = home
    g["awayTeam"]["score"] = away
    return g


def _resolve(e, monkeypatch, game, now):
    async def fresh(game_id, background=False, require_fresh=False):
        assert require_fresh is True  # settlement stays on fresh reads
        return game

    monkeypatch.setattr(main.data, "get_game_summary", fresh)
    return asyncio.run(asyncio.wait_for(
        main._resolve_predictions(session_factory=e.Session, now=now), 20))


def _place_away_spread(e):
    put(e, "nfl", make_game())
    e.live.quote = make_quote(spread=-15.5, spread_home_odds=-110, spread_away_odds=-105)
    r = post(e, "nfl", live_body("spread", "AWY", -105, 15.5))
    assert r.status_code == 200, r.text
    [p] = rows(e)
    assert p.line_spread == -15.5  # stored in the HOME perspective
    assert p.game_start_time == KICKOFF
    return p.id


@pytest.mark.parametrize("home,away", [(20, 10), (30, 10), (10, 20), (26, 10), (25, 10)])
def test_live_away_spread_graded_on_full_game_final(env, monkeypatch, home, away):
    # Spread is the HOME line -15.5 (home gives 15.5). The away pick covers when home wins by
    # less than 15.5 or loses; the full-game final score is used.
    expected = (home - away) < 15.5
    pid = _place_away_spread(env)
    n = _resolve(env, monkeypatch, _final(home, away), LATER)
    assert n == 1
    db = env.Session()
    p = db.get(Prediction, pid)
    assert p.is_correct is expected
    assert p.points_awarded == (round(10 * p.payout_multiplier) if expected else -10)
    db.close()


def test_live_away_spread_cover_and_miss_explicit(env, monkeypatch):
    pid = _place_away_spread(env)
    assert _resolve(env, monkeypatch, _final(24, 10), LATER) == 1  # home by 14 < 15.5: away covers
    db = env.Session()
    assert db.get(Prediction, pid).is_correct is True
    db.close()


def test_live_spread_miss(env, monkeypatch):
    pid = _place_away_spread(env)
    assert _resolve(env, monkeypatch, _final(30, 10), LATER) == 1  # home by 20: away misses
    db = env.Session()
    assert db.get(Prediction, pid).is_correct is False
    db.close()


def test_live_push_is_a_loss_for_a_straight_pick(env, monkeypatch):
    put(env, "nfl", make_game())
    env.live.quote = make_quote(spread=-14.0, spread_home_odds=-110, spread_away_odds=-105)
    assert post(env, "nfl", live_body("spread", "AWY", -105, 14.0)).status_code == 200
    assert _resolve(env, monkeypatch, _final(24, 10), LATER) == 1  # home by exactly 14
    [p] = rows(env)
    assert p.is_correct is False and p.points_awarded == -10


def test_buffer_is_measured_from_kickoff(env, monkeypatch):
    pid = _place_away_spread(env)
    # 3 h after kickoff: inside the 4 h buffer, so not settled yet even though the game is final
    assert _resolve(env, monkeypatch, _final(24, 10), KICKOFF + timedelta(hours=3)) == 0
    db = env.Session()
    assert db.get(Prediction, pid).is_correct is None
    db.close()


@pytest.mark.parametrize("over", [{"spread": None}, {"spread_away_odds": None}])
def test_null_line_refusal_still_holds(env, over):
    put(env, "nfl", make_game())
    env.live.quote = make_quote(**over)
    r = post(env, "nfl", live_body("spread", "AWY", -105, 15.5))
    assert r.status_code == 400 and err(r)["code"] in ("live_off", "live_unavailable")
    assert rows(env) == []


# ---- Phase 10 plan 05: a live PARLAY leg is graded by the parlay resolver (D-08) -------------------

@pytest.mark.parametrize("home,away,expected", [(24, 10, "won"), (30, 10, "lost")])
def test_live_leg_graded_by_parlay_resolver(home, away, expected):
    from src.models import ParlayLeg
    from tests.test_parlay_resolution_job import Env as ParlayEnv, gm

    k = datetime(2026, 11, 3, 17, 0, 0)
    pe = ParlayEnv()
    db = pe.f()
    from src.models import User

    user = User(username="live_u", email="live_u@x.com")
    db.add(user)
    pred = Prediction(prediction_type="parlay", sport="mixed", game_id="parlay", game_name="P",
                      pick="2 legs", wager_amount=100.0, game_start_time=k, scoring_version=3,
                      created_at=k + timedelta(hours=1), placed_live=True)  # placed an hour in
    pred.users.append(user)
    db.add(pred)
    db.flush()
    db.add(ParlayLeg(  # live away-spread leg: HOME-perspective line in the real column `line`
        prediction_id=pred.id, sport="nfl", game_id="1", game_start_time=k, market="spread",
        pick="AWY", line=-15.5, odds_at_pick=-105, decimal_at_pick=1.95, leg_status="pending",
        placed_live=True, odds_source="the_odds_api", odds_provider="DraftKings", odds_as_of=k))
    db.add(ParlayLeg(
        prediction_id=pred.id, sport="nfl", game_id="2", game_start_time=k, market="moneyline",
        pick="HOM", line=None, odds_at_pick=-150, decimal_at_pick=1.67, leg_status="pending"))
    db.commit()
    pid = pred.id
    db.close()
    pe.games[("nfl", "1")] = gm(home, away)
    pe.games[("nfl", "2")] = gm(24, 10)

    # (a) 3 h 59 m after kickoff: inside SETTLE_BUFFER, nothing graded
    assert pe.run(now=k + timedelta(hours=3, minutes=59)) == 0
    assert [l.leg_status for l in pe.legs(pid)] == ["pending", "pending"]
    # (b) 4 h after kickoff: graded although it is BEFORE created_at + 4 h (the buffer is kickoff-based)
    assert k + timedelta(hours=4) < pred.created_at + timedelta(hours=4)
    pe.run(now=k + timedelta(hours=4))
    leg = pe.legs(pid)[0]
    assert leg.leg_status == expected
    assert (leg.home_score_final, leg.away_score_final) == (home, away)
