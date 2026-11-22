"""Margin map, win map and game projection (R-10)."""
import numpy as np
import pytest

from src.lab.ratings.margin_win import DEFAULT_WIN_MAP, fit_margin_map, fit_win_map, win_prob
from src.lab.ratings.ridge_unit import (
    fit_ratings_from_frame, load_game_frame, load_play_frame, project_game,
)
from tests.lab._league import kickoff_for, seed_league


def test_margin_map_recovers_a_known_linear_relation():
    rng = np.random.default_rng(11)
    d = rng.normal(0, 3, 400)
    margin = 1.5 + 2.0 * d + rng.normal(0, 4.0, 400)
    a, b, sd = fit_margin_map(d, margin)
    assert a == pytest.approx(1.5, abs=0.6)
    assert b == pytest.approx(2.0, abs=0.15)
    assert sd == pytest.approx(4.0, abs=0.5)


def test_margin_map_exact_without_noise():
    d = np.array([-2.0, -1.0, 0.0, 1.0, 2.0, 3.0])
    a, b, sd = fit_margin_map(d, 0.5 + 3.0 * d)
    assert (a, b) == (pytest.approx(0.5), pytest.approx(3.0))
    assert sd == pytest.approx(0.0, abs=1e-9)


def test_margin_map_needs_three_games_and_matching_shapes():
    with pytest.raises(ValueError):
        fit_margin_map([1.0, 2.0], [3.0, 4.0])
    with pytest.raises(ValueError):
        fit_margin_map([1.0, 2.0, 3.0], [1.0, 2.0])


def test_win_map_is_monotone_increasing_and_centered():
    rng = np.random.default_rng(3)
    margin = rng.normal(0, 10, 3000)
    p_true = 1 / (1 + np.exp(-0.15 * margin))
    wins = (rng.random(3000) < p_true).astype(int)
    coef, intercept = fit_win_map(margin, wins)
    assert coef == pytest.approx(0.15, abs=0.03)
    assert abs(intercept) < 0.15
    probs = [win_prob((coef, intercept), m) for m in range(-30, 31)]
    assert all(b > a for a, b in zip(probs, probs[1:]))
    assert win_prob((coef, intercept), 0.0) == pytest.approx(0.5, abs=0.04)
    assert 0.0 < probs[0] < probs[-1] < 1.0


def test_win_map_with_a_single_outcome_falls_back_to_the_default():
    assert fit_win_map([1.0, 2.0, 3.0], [1, 1, 1]) == DEFAULT_WIN_MAP
    assert win_prob(DEFAULT_WIN_MAP, 0.0) == pytest.approx(0.5)


def test_win_map_survives_perfectly_separable_data():
    coef, _ = fit_win_map([-9, -6, -3, 3, 6, 9], [0, 0, 0, 1, 1, 1])
    assert coef > 0


@pytest.fixture
def fit(lab_db):
    seed_league(lab_db)
    plays, games = load_play_frame(lab_db), load_game_frame(lab_db)
    result = fit_ratings_from_frame(plays, games, kickoff_for(2024, 3), 1.0, min_plays=100)
    assert result is not None
    return result


def test_projection_is_ordered_and_ranges_bracket_the_point(fit):
    for home, away in (("AAA", "DDD"), ("DDD", "AAA"), ("BBB", "CCC")):
        out = project_game(fit, home, away)
        assert out["margin_lo"] <= out["margin_hat"] <= out["margin_hi"]
        assert out["p_lo"] <= out["p_home"] <= out["p_hi"]
        assert 0.0 <= out["p_lo"] and out["p_hi"] <= 1.0


def test_the_stronger_team_is_projected_to_win_more_often(fit):
    strong_home = project_game(fit, "AAA", "DDD")
    weak_home = project_game(fit, "DDD", "AAA")
    assert strong_home["margin_hat"] > weak_home["margin_hat"]
    assert strong_home["p_home"] > 0.5 > weak_home["p_home"]


def test_contribution_terms_sum_with_the_intercept_to_the_margin(fit):
    for home, away in (("AAA", "DDD"), ("CCC", "BBB"), ("DDD", "AAA")):
        out = project_game(fit, home, away)
        keys = [c["key"] for c in out["contributions"]]
        assert keys == ["home_pass_off_vs_away_pass_def", "home_rush_off_vs_away_rush_def",
                        "away_pass_off_vs_home_pass_def", "away_rush_off_vs_home_rush_def", "home_field"]
        total = fit.a + sum(c["points"] for c in out["contributions"])
        assert total == pytest.approx(out["margin_hat"], abs=1e-9)


def test_swapping_sides_flips_the_team_terms_but_not_the_home_field(fit):
    one = {c["key"]: c["points"] for c in project_game(fit, "AAA", "DDD")["contributions"]}
    two = {c["key"]: c["points"] for c in project_game(fit, "DDD", "AAA")["contributions"]}
    assert one["home_field"] == pytest.approx(two["home_field"])
    assert one["home_pass_off_vs_away_pass_def"] == pytest.approx(-two["away_pass_off_vs_home_pass_def"])


def test_unknown_team_returns_none(fit):
    assert project_game(fit, "AAA", "ZZZ") is None
    assert project_game(fit, "ZZZ", "AAA") is None
