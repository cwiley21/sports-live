"""Pure parlay leg outcome, settlement and cover hint tests."""
import pytest

from src.core.parlay import (
    ParlayError, american_to_decimal as D, cover_hint, is_busted, leg_margin,
    leg_result, settle_parlay,
)


def R(market, pick, hs, as_, line):
    return leg_result(market, pick, "CHI", "GB", hs, as_, line)


def test_home_spread_both_line_signs():
    assert R("spread", "CHI", 24, 17, -3) == "won"
    assert R("spread", "CHI", 20, 17, -3) == "push"
    assert R("spread", "CHI", 20, 18, -3) == "lost"
    assert R("spread", "CHI", 17, 24, 3) == "lost"
    assert R("spread", "CHI", 17, 20, 3) == "push"
    assert R("spread", "CHI", 17, 19, 3) == "won"


def test_away_spread_both_line_signs():
    assert R("spread", "GB", 24, 20, -3) == "lost"
    assert R("spread", "GB", 24, 21, -3) == "push"
    assert R("spread", "GB", 24, 22, -3) == "won"
    assert R("spread", "GB", 17, 24, 3) == "won"
    assert R("spread", "GB", 17, 20, 3) == "push"
    assert R("spread", "GB", 17, 19, 3) == "lost"


def test_over_under():
    assert R("over_under", "OVER", 24, 21, 44.5) == "won"
    assert R("over_under", "OVER", 24, 20, 44.5) == "lost"
    assert R("over_under", "UNDER", 24, 20, 44.5) == "won"
    assert R("over_under", "UNDER", 24, 21, 44.5) == "lost"
    assert R("over_under", "OVER", 24, 21, 45) == "push"
    assert R("over_under", "UNDER", 24, 21, 45) == "push"


def test_moneyline():
    assert R("moneyline", "CHI", 24, 21, None) == "won"
    assert R("moneyline", "GB", 24, 21, None) == "lost"
    assert R("moneyline", "GB", 21, 24, None) == "won"
    assert R("moneyline", "CHI", 21, 21, None) == "push"
    assert R("moneyline", "chi", 24, 21, None) == "won"


def test_missing_line_or_bad_pick():
    assert R("spread", "CHI", 24, 21, None) is None
    assert R("over_under", "OVER", 24, 21, None) is None
    assert R("moneyline", "XXX", 24, 21, None) is None
    assert R("spread", "XXX", 24, 21, -3) is None
    assert R("over_under", "CHI", 24, 21, 40) is None


def _s(game_key, dec, status):
    return {"game_key": game_key, "decimal": dec, "status": status}


def test_settle_all_won_two_games():
    r = settle_parlay([_s("a", D(-110), "won"), _s("b", D(-110), "won")], 100)
    assert r["is_correct"] is True
    assert r["points"] == 264
    assert r["effective_legs"] == 2
    assert round(r["decimal_final"], 4) == 3.6446


def test_settle_push_drop_reprices():
    legs = [_s("a", D(150), "won"), _s("a", D(-110), "won"), _s("a", D(100), "push")]
    r = settle_parlay(legs, 100)
    assert round(r["decimal_final"], 4) == 3.8182
    assert r["points"] == 282
    assert r["effective_legs"] == 2


def test_settle_two_pushes_leaves_straight():
    legs = [_s("a", D(150), "won"), _s("a", D(-110), "push"), _s("a", D(100), "void")]
    r = settle_parlay(legs, 100)
    assert r["effective_legs"] == 1
    assert r["decimal_final"] == 2.5
    assert r["points"] == 150
    assert r["is_correct"] is True


def test_settle_all_push_or_void_refunds():
    r = settle_parlay([_s("a", 2.0, "push"), _s("b", 2.0, "void")], 100)
    assert r["is_correct"] is None
    assert r["points"] == 0
    assert r["decimal_final"] == 1.0
    assert r["effective_legs"] == 0
    assert r["void_reason"] == "all_legs_void_or_push"


def test_settle_any_lost_loses_stake():
    legs = [_s("a", 2.0, "lost"), _s("b", 2.0, "push"), _s("c", 2.0, "won")]
    r = settle_parlay(legs, 50)
    assert r["is_correct"] is False
    assert r["points"] == -50
    assert r["decimal_final"] is None


def test_settle_pending_raises():
    with pytest.raises(ParlayError):
        settle_parlay([_s("a", 2.0, "pending"), _s("b", 2.0, "won")], 100)


def test_cover_hint():
    def H(market, pick, hs, as_, line):
        return cover_hint(market, pick, "CHI", "GB", hs, as_, line)

    assert H("moneyline", "CHI", 14, 10, None) == "covering"
    assert H("moneyline", "GB", 14, 10, None) == "not_covering"
    assert H("moneyline", "GB", 10, 10, None) == "push"
    assert H("spread", "CHI", 14, 10, -3) == "covering"
    assert H("spread", "CHI", 14, 10, -7) == "not_covering"
    assert H("spread", "GB", 14, 10, -4) == "push"
    assert H("over_under", "OVER", 24, 21, 44.5) == "covering"
    assert H("over_under", "OVER", 24, 20, 44.5) == "not_covering"
    assert H("over_under", "UNDER", 24, 21, 45) == "push"
    assert H("spread", "CHI", 14, 10, None) is None


def test_leg_margin_value():
    assert leg_margin("spread", "GB", "CHI", "GB", 24, 20, -3) == -1


def test_is_busted():
    assert is_busted(["won", "lost", "pending"]) is True
    assert is_busted(["won", "push", "void", "pending"]) is False
    assert is_busted([]) is False
