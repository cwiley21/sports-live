"""Market baseline: unrounded implied probability and proportional vig removal."""
import math
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.lab.baselines import market
from src.lab.baselines.market import (
    implied, market_margin_from_row, market_prob_from_row, no_vig_home,
)
from src.lab.baselines.simple import always_home_pick, expanding_home_rate

MARKET_SRC = Path(market.__file__).read_text(encoding="utf-8")


def test_implied_positive_and_negative():
    assert implied(250) == pytest.approx(100 / 350)
    assert implied(-110) == pytest.approx(0.52381, abs=1e-5)
    assert implied(100) == 0.5
    assert implied(-100) == 0.5


@pytest.mark.parametrize("bad", [None, 0, 50, -50, 99, -99, "abc", float("nan"), float("inf"), True])
def test_implied_invalid_returns_none(bad):
    assert implied(bad) is None


def test_no_vig_home_known_value():
    # research quoted 0.5703; the arithmetic is 0.6 / (0.6 + 0.43478) = 0.57983
    assert no_vig_home(-150, 130) == pytest.approx(0.57983, abs=1e-4)


def test_no_vig_even_market_is_half():
    assert no_vig_home(-110, -110) == pytest.approx(0.5)


@pytest.mark.parametrize("home,away", [(-150, 130), (-110, -110), (250, -300), (-1000, 650)])
def test_no_vig_sides_sum_to_one(home, away):
    assert no_vig_home(home, away) + no_vig_home(away, home) == pytest.approx(1.0)


def test_no_vig_removes_the_margin():
    # raw implied probabilities exceed 1 (the vig); the no-vig pair does not
    assert implied(-150) + implied(130) > 1.0
    assert 0.0 < no_vig_home(-150, 130) < 1.0


def test_no_vig_invalid_side_returns_none():
    assert no_vig_home(None, -110) is None
    assert no_vig_home(-110, None) is None
    assert no_vig_home(0, -110) is None


def test_results_are_not_rounded():
    p = no_vig_home(-150, 130)
    assert round(p, 4) != p  # more than four decimals survive
    raw = implied(130)
    assert round(raw, 4) != raw


def test_module_does_not_use_the_rounded_helper():
    # PATTERNS constraint 6: the production helper rounds to 4 decimals, so the lab must not use it.
    assert "_american_to_prob" not in MARKET_SRC
    assert "src.data.odds" not in MARKET_SRC
    assert not re.search(r"\bround\(", MARKET_SRC)


def test_market_module_has_no_sklearn_import():
    assert "sklearn" not in MARKET_SRC


def test_market_prob_from_row_object_and_dict():
    row = SimpleNamespace(home_moneyline=-150, away_moneyline=130)
    assert market_prob_from_row(row) == pytest.approx(0.57983, abs=1e-4)
    assert market_prob_from_row({"home_moneyline": -150, "away_moneyline": 130}) == pytest.approx(0.57983, abs=1e-4)
    assert market_prob_from_row(SimpleNamespace(home_moneyline=None, away_moneyline=130)) is None
    assert market_prob_from_row(SimpleNamespace()) is None


def test_market_margin_sign_one_game_per_sign():
    home_fav = SimpleNamespace(home_spread=-3.5)   # home favored by 3.5 -> expected margin +3.5
    away_fav = SimpleNamespace(home_spread=6.0)    # home underdog by 6 -> expected margin -6
    assert market_margin_from_row(home_fav) == 3.5
    assert market_margin_from_row(away_fav) == -6.0
    assert market_margin_from_row(SimpleNamespace(home_spread=None)) is None


def test_market_margin_matches_seeded_league_sign(lab_db):
    from tests.lab._league import seed_league
    from src.models import NflverseGame

    ns = seed_league(lab_db)
    stronger_home = [fx for fx in ns.fixtures if fx["spread_line"] > 0][0]
    row = lab_db.get(NflverseGame, stronger_home["game_id"])
    assert market_margin_from_row(row) == pytest.approx(stronger_home["spread_line"])
    assert market_prob_from_row(row) > 0.5  # home favored -> market probability above one half


def test_expanding_home_rate():
    assert expanding_home_rate([]) == 0.5
    assert expanding_home_rate([True, True, False, False, True]) == pytest.approx(0.6)
    assert expanding_home_rate([None, True]) == 1.0
    assert math.isclose(expanding_home_rate(iter([1, 0, 0, 0])), 0.25)


def test_always_home_pick_is_class_one():
    assert always_home_pick() == 1
