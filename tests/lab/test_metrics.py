"""Metrics: Brier, log loss, calibration, skill vs market and the game-level bootstrap."""
import math

import numpy as np
import pytest

from src.lab import metrics as m
from src.lab.metrics import (
    BOOTSTRAP_SEED, accuracy, bootstrap_ci, brier, brier_skill, calibration_bins, log_loss_clipped,
    mae_vs_market_spread, summarize_binary, wilson_interval,
)


def _season(n=300, seed=7, skill=0.0):
    """Synthetic games: a market probability, and a model equal to it plus `skill` of the true signal."""
    rng = np.random.default_rng(seed)
    p_true = np.clip(rng.normal(0.55, 0.15, n), 0.05, 0.95)
    y = (rng.random(n) < p_true).astype(float)
    p_market = np.clip(p_true + rng.normal(0, 0.05, n), 0.02, 0.98)
    p_model = np.clip(p_market + skill * (p_true - p_market), 0.02, 0.98)
    return y, p_model, p_market


def test_brier_perfect_and_constant_half():
    y = np.array([1, 0, 1, 1, 0])
    assert brier(y, y) == 0.0
    assert brier(y, np.full(5, 0.5)) == pytest.approx(0.25)
    assert brier([1], [0.0]) == 1.0


def test_log_loss_is_clipped_and_finite():
    y = np.array([1.0, 0.0])
    assert math.isfinite(log_loss_clipped(y, np.array([0.0, 1.0])))  # worst possible picks
    assert log_loss_clipped(y, np.array([0.0, 1.0])) == pytest.approx(-math.log(m.LOG_LOSS_EPS), rel=1e-3)  # 1 - 1e-15 is inexact in floats
    assert log_loss_clipped([1, 0], [0.5, 0.5]) == pytest.approx(math.log(2))


def test_accuracy_at_one_half_and_tie_goes_home():
    assert accuracy([1, 0, 1], [0.7, 0.4, 0.2]) == pytest.approx(2 / 3)
    assert accuracy([1, 1, 0], [0.5, 0.5, 0.5]) == pytest.approx(2 / 3)


def test_calibration_bin_counts_sum_to_n_including_edge_values():
    y, p, _ = _season(500)
    p = np.concatenate([p, [0.0, 0.1, 0.5, 1.0]])  # values exactly on bin edges
    y = np.concatenate([y, [0, 1, 1, 1]])
    bins = calibration_bins(y, p, n_bins=10)
    assert sum(b["n"] for b in bins) == len(y)
    for b in bins:
        assert b["lo"] <= b["mean_p"] <= b["hi"] + 1e-12
        assert 0.0 <= b["frac_pos"] <= 1.0
    assert calibration_bins([], []) == []


def test_calibration_matches_hand_count():
    p = [0.05, 0.05, 0.95, 0.95, 0.95]
    y = [0, 1, 1, 1, 0]
    low, high = calibration_bins(y, p, n_bins=10)
    assert (low["n"], low["frac_pos"], low["mean_p"]) == (2, 0.5, pytest.approx(0.05))
    assert (high["n"], high["frac_pos"]) == (3, pytest.approx(2 / 3))


def test_skill_sign_better_model_positive_worse_negative():
    y = np.array([1, 0, 1, 0, 1, 0, 1, 1])
    market = np.full(8, 0.5)
    better = np.where(y == 1, 0.7, 0.3)
    worse = np.where(y == 1, 0.3, 0.7)
    assert brier_skill(y, better, market) > 0
    assert brier_skill(y, worse, market) < 0
    assert brier_skill(y, market, market) == 0.0


def test_bootstrap_is_reproducible_with_the_fixed_seed():
    y, pm, pk = _season(200, skill=0.5)
    a = bootstrap_ci(brier_skill, (y, pm, pk))
    b = bootstrap_ci(brier_skill, (y, pm, pk))
    assert a == b
    assert a == bootstrap_ci(brier_skill, (y, pm, pk), seed=BOOTSTRAP_SEED)
    assert a != bootstrap_ci(brier_skill, (y, pm, pk), seed=BOOTSTRAP_SEED + 1)
    assert a[0] < a[1]


def test_bootstrap_interval_widens_as_n_shrinks():
    y, pm, pk = _season(1200, skill=0.5)
    wide = bootstrap_ci(brier_skill, (y[:60], pm[:60], pk[:60]))
    narrow = bootstrap_ci(brier_skill, (y, pm, pk))
    assert (wide[1] - wide[0]) > (narrow[1] - narrow[0])


def test_bootstrap_resamples_whole_games_together():
    # if outcome and probability stayed paired, a perfect model keeps a Brier of exactly 0 on every resample
    y = np.array([1, 0, 1, 0, 1, 1, 0, 0], dtype=float)
    lo, hi = bootstrap_ci(lambda yy, pp: brier(yy, pp), (y, y.copy()), n=200)
    assert lo == 0.0 and hi == 0.0


def test_bootstrap_empty_input_is_nan():
    lo, hi = bootstrap_ci(brier_skill, (np.array([]), np.array([]), np.array([])))
    assert math.isnan(lo) and math.isnan(hi)


def test_skill_ci_includes_zero_for_model_equal_to_market():
    y, _, pk = _season(300)
    out = summarize_binary(y, pk.copy(), p_market=pk)
    assert out["skill_vs_market"] == 0.0
    assert out["skill_ci_includes_zero"] is True
    assert out["n_common"] == 300


def test_clear_edge_excludes_zero():
    rng = np.random.default_rng(3)
    y = (rng.random(2000) < 0.5).astype(float)
    pk = np.full(2000, 0.5)
    pm = np.where(y == 1, 0.75, 0.25)  # an oracle-like model
    out = summarize_binary(y, pm, p_market=pk)
    assert out["skill_vs_market"] > 0.5
    assert out["skill_ci_includes_zero"] is False


def test_summarize_binary_shape_and_missing_market_rows():
    y, pm, pk = _season(120, skill=0.3)
    pk = pk.copy()
    pk[:20] = np.nan  # no closing line for these games
    elo = np.clip(pm + 0.02, 0, 1)
    const = np.full(120, 0.55)
    out = summarize_binary(y, pm, p_market=pk, p_elo=elo, p_const=const)
    assert out["model"]["n"] == 120
    assert out["market"]["n"] == 100
    assert out["n_common"] == 100
    for key in ("model", "market", "elo", "const"):
        assert set(out[key]) == {"n", "brier", "log_loss", "accuracy", "accuracy_ci"}
        lo, hi = out[key]["accuracy_ci"]
        assert lo <= out[key]["accuracy"] <= hi
    assert sum(b["n"] for b in out["calibration"]) == 120
    assert isinstance(out["skill_ci_includes_zero"], bool)


def test_summarize_binary_without_a_market():
    y, pm, _ = _season(50)
    out = summarize_binary(y, pm)
    assert out["market"] is None and out["skill_vs_market"] is None
    assert out["n_common"] == 0 and out["skill_ci_includes_zero"] is None


def test_wilson_interval():
    lo, hi = wilson_interval(60, 100)
    assert lo < 0.6 < hi
    assert (lo, hi) == pytest.approx((0.5020, 0.6906), abs=1e-3)
    assert wilson_interval(0, 0) == (None, None)
    assert wilson_interval(10, 10)[1] == 1.0


def test_mae_vs_market_spread_uses_common_games_only():
    out = mae_vs_market_spread([10, -3, 7, 0], [8, -1, np.nan, 0], [6, -3, 7, np.nan])
    assert out["n_common"] == 2
    assert out["mae_model"] == pytest.approx((2 + 2) / 2)
    assert out["mae_market"] == pytest.approx((4 + 0) / 2)
    assert out["mae_diff"] == pytest.approx(0.0)
    assert mae_vs_market_spread([1], [np.nan], [1])["mae_model"] is None


def test_metrics_module_uses_fixed_seed_and_no_cv_helpers():
    import inspect
    src = inspect.getsource(m)
    assert "default_rng(seed)" in src and "seed: int = BOOTSTRAP_SEED" in src
    for word in ("KFold", "train_test_split", "shuffle"):
        assert word not in src


# ---- summarize_regression (plan 15.1-16) ----

def test_summarize_regression_errors_baselines_and_difference_interval():
    import numpy as np
    from src.lab import metrics
    y = np.array([3.0, -7.0, 10.0, 0.0, 14.0, -3.0])
    model = y + np.array([1.0, -1.0, 1.0, -1.0, 1.0, -1.0])         # off by 1 point everywhere
    mean = np.full(6, float(y.mean()))
    market = y + 3.0
    out = metrics.summarize_regression(y, model, {"train_mean": mean, "market": market}, n_bootstrap=200, seed=1)
    assert out["model"]["n"] == 6 and out["model"]["mae"] == pytest.approx(1.0)
    assert out["model"]["rmse"] == pytest.approx(1.0)
    assert 0.9 < out["model"]["r2_vs_train_mean"] < 1.0
    assert out["baselines"]["market"]["mae"] == pytest.approx(3.0)
    d = out["vs_baseline"]["market"]
    assert d["n_common"] == 6 and d["mae_diff"] == pytest.approx(-2.0)  # negative: the model is closer
    assert d["ci"][0] <= d["mae_diff"] <= d["ci"][1]
    again = metrics.summarize_regression(y, model, {"train_mean": mean, "market": market}, n_bootstrap=200, seed=1)
    assert again == out  # seeded


def test_summarize_regression_uses_only_common_rows_and_returns_none_without_a_baseline():
    import numpy as np
    from src.lab import metrics
    y = np.array([1.0, 2.0, 3.0, 4.0])
    yh = np.array([1.5, 2.5, 3.5, 4.5])
    partial = np.array([np.nan, 2.0, np.nan, 4.0])
    out = metrics.summarize_regression(y, yh, {"market": partial, "none": np.full(4, np.nan)}, n_bootstrap=50)
    assert out["vs_baseline"]["market"]["n_common"] == 2
    assert out["baselines"]["none"] is None and out["vs_baseline"]["none"] is None


def test_summarize_regression_never_raises_on_empty_or_constant_input():
    import numpy as np
    from src.lab import metrics
    empty = metrics.summarize_regression([], [], {"market": []}, n_bootstrap=10)
    assert empty["model"] is None and empty["vs_baseline"]["market"] is None
    const = metrics.summarize_regression([2.0, 2.0, 2.0], [2.0, 2.0, 2.0], {"train_mean": [2.0, 2.0, 2.0]},
                                         n_bootstrap=10)
    assert const["model"]["mae"] == 0.0 and const["model"]["r2_vs_train_mean"] is None


# ---- cluster bootstrap (ENG-WR-04) ----------------------------------------------------------------------

def test_the_cluster_sampler_draws_whole_groups():
    groups = np.array(["g1", "g2", "g1", "g3", "g2", "g1"])
    draw = m._cluster_sampler(groups, len(groups))
    rng = np.random.default_rng(0)
    for _ in range(50):
        idx = draw(rng)
        picked = groups[idx]
        for g in set(picked):                              # every drawn group comes with all of its rows
            assert (picked == g).sum() % (groups == g).sum() == 0


def _correlated_player_games(n_games=120, per_game=10, seed=4):
    rng = np.random.default_rng(seed)
    game = np.repeat(np.arange(n_games), per_game)
    shock = rng.normal(scale=4.0, size=n_games)[game]       # a shared game effect (pace, blowout)
    y = 20 + shock + rng.normal(scale=1.0, size=len(game))
    model = np.full(len(game), 20.0)
    line = 20 + shock * 0.5 + rng.normal(scale=1.0, size=len(game))
    return y, model, line, game


def test_game_clustered_intervals_are_wider_for_correlated_player_games_and_reproducible():
    y, model, line, game = _correlated_player_games()
    rows = m.summarize_regression(y, model, {"bench_line": line})["vs_baseline"]["bench_line"]["ci"]
    clustered = m.summarize_regression(y, model, {"bench_line": line},
                                       groups=game)["vs_baseline"]["bench_line"]["ci"]
    assert clustered[1] - clustered[0] > 1.5 * (rows[1] - rows[0])
    again = m.summarize_regression(y, model, {"bench_line": line}, groups=game)["vs_baseline"]["bench_line"]["ci"]
    assert again == clustered


def test_without_groups_the_row_bootstrap_is_unchanged():
    y, model, line, _ = _correlated_player_games()
    a = m.bootstrap_ci(m._mae_diff, (y, model, line))
    assert a == m.bootstrap_ci(m._mae_diff, (y, model, line), groups=None)
