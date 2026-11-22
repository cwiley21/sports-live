"""From a rating difference to a point margin to a win probability (R-10).

Learner note. The ridge ratings give an expected EPA gap per play, `d` (in "points per play times plays").
Two small fits turn it into things a person can read:

1. margin map: margin = a + b * d, ordinary least squares on training games. `a` is the average home
   edge not already inside `d`, `b` rescales EPA into real scoreboard points. The spread of what is left
   over (`resid_sd`) says how wrong a typical projection is, which is where the range comes from.
2. win map: a margin of 3 and a margin of 14 do not win at the same rate. A one-feature logistic
   regression of "home team won" on the projected margin learns that curve from the same games.
   `C=1e6` makes the fit effectively unpenalised, so the curve is not shrunk toward 50 percent.

Both maps are fit on the training games only and then applied to the game being projected, so nothing
about the target game reaches them. The training-game values of `d` are in-sample (the ratings saw those
games), so the maps are a little optimistic; the walk-forward backtest (plan 09) measures real accuracy.
"""
from __future__ import annotations

import warnings
from typing import Sequence

import numpy as np
from scipy.special import expit

# 80 percent central band of a normal residual: z for the 90th percentile.
Z_80 = 1.2816

# Used only when the training games are all home wins or all losses (a logistic fit has no slope then).
# Roughly the usual NFL rule of thumb: each point of margin is worth about 14 percent in log-odds.
DEFAULT_WIN_MAP = (0.14, 0.0)


def fit_margin_map(d: Sequence[float], margin: Sequence[float]) -> tuple[float, float, float]:
    """Least squares margin = a + b * d. Returns (a, b, resid_sd) with resid_sd using ddof=2."""
    x = np.asarray(d, dtype=float)
    y = np.asarray(margin, dtype=float)
    if x.shape != y.shape or x.ndim != 1:
        raise ValueError("d and margin must be 1-D arrays of equal length")
    if len(x) < 3:
        raise ValueError("need at least 3 games to fit the margin map")
    design = np.column_stack([np.ones_like(x), x])
    (a, b), *_ = np.linalg.lstsq(design, y, rcond=None)
    resid = y - (a + b * x)
    resid_sd = float(np.sqrt(np.sum(resid ** 2) / (len(x) - 2)))
    return float(a), float(b), resid_sd


def fit_win_map(margin_hat: Sequence[float], home_win: Sequence[int]) -> tuple[float, float]:
    """Logistic regression of home win (1/0) on projected margin. Returns (coef, intercept)."""
    from sklearn.linear_model import LogisticRegression

    x = np.asarray(margin_hat, dtype=float).reshape(-1, 1)
    y = np.asarray(home_win, dtype=int)
    if len(np.unique(y)) < 2:
        return DEFAULT_WIN_MAP
    with warnings.catch_warnings():
        # perfectly separable training data (tiny leagues) is legal; the large C just makes the slope big
        warnings.simplefilter("ignore")
        model = LogisticRegression(C=1e6, solver="lbfgs", max_iter=1000)
        model.fit(x, y)
    return float(model.coef_[0][0]), float(model.intercept_[0])


def win_prob(win_map: tuple[float, float], margin: float) -> float:
    """Home win probability for a projected margin under (coef, intercept)."""
    coef, intercept = win_map
    return float(expit(coef * margin + intercept))
