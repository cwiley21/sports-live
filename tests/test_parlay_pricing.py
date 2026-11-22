"""Pure parlay pricing / validation tests."""
import pytest

from src.core.parlay import (
    ParlayError, american_to_decimal, combined_decimal, current_leg_price,
    decimal_to_american, find_moved_legs, leg_home_line, profit_for, validate_legs,
)

D = american_to_decimal


@pytest.mark.parametrize("legs,dec,am,profit", [
    ([("a", D(-110)), ("b", D(-110))], 3.6446, 264, 264),
    ([("a", D(-150)), ("a", D(-110))], 2.5455, 155, 155),
    ([("a", D(150)), ("a", D(-110)), ("a", D(100))], 6.1091, 511, 511),
    ([("a", D(-110)), ("a", D(-110)), ("b", D(120)), ("b", D(-150))], 8.5527, 755, 755),
    ([("a", D(-110)), ("b", D(-110)), ("c", D(-110))], 6.9579, 596, 596),
])
def test_worked_examples(legs, dec, am, profit):
    d = combined_decimal(legs)
    assert round(d, 4) == dec
    assert decimal_to_american(d) == am
    p = profit_for(100, d)
    assert p == profit
    assert 100 + p == 100 + profit


def test_stake_50_example():
    d = combined_decimal([("a", D(-110)), ("b", D(-110)), ("c", D(-110))])
    assert profit_for(50, d) == 298
    assert 50 + profit_for(50, d) == 348


def test_haircut_count_three_in_one_game():
    assert combined_decimal([("a", 2.0)] * 3) == round(8 * 0.64, 6)


def test_empty_and_zero_odds():
    with pytest.raises(ParlayError):
        combined_decimal([])
    with pytest.raises(ParlayError):
        american_to_decimal(0)


def test_leg_home_line():
    assert leg_home_line("spread", "CHI", "CHI", "GB", -3) == -3
    assert leg_home_line("spread", "GB", "CHI", "GB", 3) == -3
    assert leg_home_line("over_under", "OVER", "CHI", "GB", 44.5) == 44.5
    assert leg_home_line("moneyline", "GB", "CHI", "GB", None) is None
    with pytest.raises(ParlayError):
        leg_home_line("spread", "XXX", "CHI", "GB", 3)
    with pytest.raises(ParlayError):
        leg_home_line("over_under", "CHI", "CHI", "GB", 3)


ODDS = dict(home_ml_odds=-150, away_ml_odds=130, spread=-3, spread_odds=-110,
            total=44.5, over_odds=-105, under_odds=-115)


def test_current_leg_price():
    assert current_leg_price(ODDS, "CHI", "GB", "moneyline", "CHI") == (None, -150)
    assert current_leg_price(ODDS, "CHI", "GB", "moneyline", "GB") == (None, 130)
    assert current_leg_price(ODDS, "CHI", "GB", "spread", "GB") == (-3, -110)
    assert current_leg_price(ODDS, "CHI", "GB", "over_under", "OVER") == (44.5, -105)
    assert current_leg_price(ODDS, "CHI", "GB", "over_under", "UNDER") == (44.5, -115)
    assert current_leg_price({}, "CHI", "GB", "moneyline", "CHI") == (None, None)
    assert current_leg_price({}, "CHI", "GB", "over_under", "OVER") == (None, None)


def _leg(**kw):
    d = dict(sport="nfl", game_id="1", market="spread", pick="CHI", home_abbr="CHI",
             away_abbr="GB", shown_line=-3, shown_odds=-110, cur_home_line=-3, cur_odds=-110)
    d.update(kw)
    return d


def test_find_moved_legs():
    assert find_moved_legs([_leg()]) == []
    m = find_moved_legs([_leg(cur_odds=-120)])
    assert m[0]["old_odds"] == -110 and m[0]["new_odds"] == -120
    m = find_moved_legs([_leg(cur_home_line=-3.5)])
    assert m[0]["new_line"] == -3.5 and m[0]["old_line"] == -3
    # away pick: shown +3 (home -3); home line moves to -4 so away sees +4
    m = find_moved_legs([_leg(pick="GB", shown_line=3, cur_home_line=-4)])
    assert m[0]["old_line"] == 3 and m[0]["new_line"] == 4
    assert find_moved_legs([_leg(pick="GB", shown_line=3, cur_home_line=-3)]) == []
    m = find_moved_legs([_leg(cur_odds=-120), _leg(game_id="2"), _leg(game_id="3", cur_home_line=-7)])
    assert [x["game_id"] for x in m] == ["1", "3"]


def _v(sport, gid, market, pick):
    return dict(sport=sport, game_id=gid, market=market, pick=pick)


def test_validate_counts():
    legs = [_v("nfl", str(i), "moneyline", "CHI") for i in range(10)]
    validate_legs(legs[:2])
    validate_legs(legs)
    with pytest.raises(ParlayError, match="2 to 10"):
        validate_legs(legs[:1])
    with pytest.raises(ParlayError, match="2 to 10"):
        validate_legs(legs + [_v("nfl", "99", "moneyline", "CHI")])


@pytest.mark.parametrize("a,b", [
    (("moneyline", "CHI"), ("moneyline", "GB")),
    (("over_under", "OVER"), ("over_under", "UNDER")),
    (("spread", "CHI"), ("spread", "GB")),
    (("spread", "CHI"), ("spread", "CHI")),
])
def test_validate_conflicts(a, b):
    with pytest.raises(ParlayError, match="Conflicting"):
        validate_legs([_v("nfl", "1", *a), _v("nfl", "1", *b)])


def test_validate_other_rules():
    with pytest.raises(ParlayError):
        validate_legs([_v("nfl", "1", "prop", "CHI"), _v("nfl", "2", "moneyline", "CHI")])
    with pytest.raises(ParlayError):
        validate_legs([_v("nfl", "1", "moneyline", " "), _v("nfl", "2", "moneyline", "CHI")])
    validate_legs([_v("nfl", "1", "moneyline", "CHI"), _v("nfl", "1", "spread", "CHI")])
    validate_legs([_v("nfl", "1", "moneyline", "CHI"), _v("nba", "1", "moneyline", "LAL")])
