"""NFL points ridge behind the projected total: pure-function cases, leakage poison, stored-model guard."""
import ast
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from src.lab.availability import RESULT_LAG
from src.lab.ratings.points_total import POINTS_ALPHAS, Z_80, fit_points_model, project_total

TEAMS = [f"T{i:02d}" for i in range(8)]
CUTOFF = datetime(2024, 10, 6, 17, 0, tzinfo=timezone.utc)


def _games(n_per_season=64, seasons=(2022, 2023, 2024), seed=1):
    rng = random.Random(seed)
    rows = []
    for s in seasons:
        start = datetime(s, 9, 8, 17, 0, tzinfo=timezone.utc)
        for g in range(n_per_season):
            h, a = rng.sample(TEAMS, 2)
            kick = start + timedelta(days=3 * g // 2)
            if kick >= CUTOFF and s == 2024:
                kick = CUTOFF - timedelta(days=10 + g % 5) - timedelta(hours=g)
            rows.append({"season": s, "home_team": h, "away_team": a, "kickoff_utc": kick,
                         "home_score": 20 + 3 * TEAMS.index(h) % 7 + rng.randint(0, 14),
                         "away_score": 17 + TEAMS.index(a) % 5 + rng.randint(0, 14)})
    return pd.DataFrame(rows)


def test_fit_returns_json_safe_dict_with_alpha_from_grid():
    model = fit_points_model(_games(), CUTOFF)
    assert model is not None
    assert model["alpha"] in POINTS_ALPHAS
    assert set(model["off"]) == set(TEAMS) == set(model["def"])
    assert model["n_games"] == 192 and model["seasons"] == [2022, 2023, 2024]
    assert model["resid_sd_total"] > 0
    import json
    json.dumps(model)


def test_fewer_than_100_games_is_none():
    assert fit_points_model(_games(n_per_season=20), CUTOFF) is None


def test_poison_games_after_cutoff_or_inside_lag_change_nothing():
    base = _games()
    clean = fit_points_model(base, CUTOFF)
    poison = pd.DataFrame([
        {"season": 2024, "home_team": "T00", "away_team": "T01", "home_score": 99, "away_score": 90,
         "kickoff_utc": CUTOFF + timedelta(days=1)},
        # inside the lag window: kicked off before the cutoff but its result is not yet knowable
        {"season": 2024, "home_team": "T02", "away_team": "T03", "home_score": 77, "away_score": 70,
         "kickoff_utc": CUTOFF - RESULT_LAG / 2},
    ])
    assert fit_points_model(pd.concat([base, poison], ignore_index=True), CUTOFF) == clean


def test_only_last_three_seasons_are_used():
    old = _games(seasons=(2019,), seed=5)
    with_old = pd.concat([_games(), old], ignore_index=True)
    assert fit_points_model(with_old, CUTOFF) == fit_points_model(_games(), CUTOFF)


def test_project_total_arithmetic_and_range():
    model = {"intercept": 20.0, "home": 1.5, "off": {"H": 2.0, "A": -1.0}, "def": {"H": 0.5, "A": -2.0},
             "resid_sd_total": 10.0}
    out = project_total(model, "H", "A")
    assert out["home_pts"] == pytest.approx(20 + 1.5 + 2.0 + -2.0)
    assert out["away_pts"] == pytest.approx(20 - 1.0 + 0.5)
    assert out["total"] == pytest.approx(out["home_pts"] + out["away_pts"])
    assert out["total_lo"] == pytest.approx(out["total"] - Z_80 * 10)
    assert out["total_hi"] == pytest.approx(out["total"] + Z_80 * 10)


def test_nfl_total_range_uses_the_same_80_percent_multiplier_as_nba_and_the_margin_range():
    from scipy.stats import norm

    from src.lab.nba import outlook as nba_outlook
    from src.lab.ratings import margin_win
    assert Z_80 == pytest.approx(norm.ppf(0.9), abs=1e-12)         # a two-sided 80 percent normal range
    assert Z_80 == nba_outlook.Z_80
    assert margin_win.Z_80 == pytest.approx(Z_80, abs=1e-4)


def _in_sample_total_sd(games):
    """The old in-sample residual SD, rebuilt with the module's own design, for comparison."""
    import numpy as np
    from sklearn.linear_model import RidgeCV
    teams = sorted(set(games["home_team"]) | set(games["away_team"]))
    idx, k = {t: i for i, t in enumerate(teams)}, len(teams)
    x, y = np.zeros((2 * len(games), 2 * k + 1)), np.zeros(2 * len(games))
    for g, r in enumerate(games.itertuples()):
        x[2 * g, idx[r.home_team]] = x[2 * g, k + idx[r.away_team]] = x[2 * g, 2 * k] = 1.0
        x[2 * g + 1, idx[r.away_team]] = x[2 * g + 1, k + idx[r.home_team]] = 1.0
        y[2 * g], y[2 * g + 1] = r.home_score, r.away_score
    pred = RidgeCV(alphas=POINTS_ALPHAS).fit(x, y).predict(x)
    return float(np.std((y[0::2] + y[1::2]) - (pred[0::2] + pred[1::2]), ddof=1))


def test_the_range_sd_comes_from_held_out_games_and_is_wider_than_in_sample():
    games = _games()
    model = fit_points_model(games, CUTOFF)
    assert model["resid_sd_total"] > _in_sample_total_sd(games)


def test_the_fit_does_not_depend_on_input_row_order():
    games = _games()
    shuffled = games.sample(frac=1.0, random_state=7).reset_index(drop=True)
    assert fit_points_model(shuffled, CUTOFF) == fit_points_model(games, CUTOFF)


def test_project_total_none_for_unknown_team_or_no_model():
    model = {"intercept": 20.0, "home": 1.5, "off": {"H": 2.0}, "def": {"H": 0.5}, "resid_sd_total": 10.0}
    assert project_total(model, "H", "ZZZ") is None
    assert project_total(None, "H", "A") is None


def test_outlook_module_does_not_import_the_fitter():
    tree = ast.parse(Path("src/lab/outlook.py").read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert "fit_points_model" not in names and "sklearn" not in " ".join(m or "" for m in mods)
    assert "src.lab.ratings.ridge_unit" in mods and "fit_ratings_from_frame" not in names
