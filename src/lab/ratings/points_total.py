"""Opponent-adjusted points model behind the NFL projected total (R-06 total, Phase 15.1 plan 15).

Learner notes.
* The EPA rating fit has no points scale, so the projected total comes from a second, separate ridge:
  every completed game contributes two rows (points scored by each side) explained by one-hot offense,
  one-hot defense and a home indicator. Predicted points for a game are
  `intercept + home (home side only) + off[team] + def[opponent]`.
* The ridge strength is chosen by RidgeCV (efficient leave-one-out) INSIDE the training rows, so no
  reported fold is used for tuning.
* The range is total plus or minus Z_80 times the SD of held-out game-total errors (5-fold by game, at the
  chosen ridge strength), not of in-sample residuals, which would make the range too narrow.
* Training rows are cut at `training_bound(cutoff)`: a game whose result is not yet knowable at the
  week's earliest as_of never enters the fit (poison tests cover this).
* These functions are pure (no Session). The weekly refresh path fits and stores the dict; the web
  request only calls `project_total` on the stored dict.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge, RidgeCV

from src.lab.availability import training_bound

POINTS_ALPHAS = (1.0, 3.0, 10.0, 30.0, 100.0, 300.0)
# Two-sided 80 percent normal range (z of the 90th percentile). The outlook UI labels total_lo..total_hi an
# "80% range", the same multiplier the NBA projection and the NFL margin range use (a 1 SD band is only ~68%).
Z_80 = 1.2815515655446004
MIN_GAMES = 100
CV_FOLDS = 5  # the residual SD behind the range comes from games held out of the fit (game-level K-fold)
SEASONS_BACK = 3  # the cutoff's season and the two before it


def _cutoff_season(cutoff: datetime) -> int:
    return cutoff.year if cutoff.month >= 3 else cutoff.year - 1


def fit_points_model(games: pd.DataFrame, cutoff: datetime) -> Optional[dict]:
    """Fit the points ridge on completed games before `training_bound(cutoff)`; json-safe dict or None."""
    cut = pd.Timestamp(cutoff)
    cut = cut.tz_localize("UTC") if cut.tzinfo is None else cut.tz_convert("UTC")
    bound = training_bound(cut)
    season = _cutoff_season(cut.to_pydatetime())
    frame = games.dropna(subset=["home_score", "away_score", "home_team", "away_team", "kickoff_utc"])
    kick = pd.to_datetime(frame["kickoff_utc"], utc=True)
    keep = (kick < bound) & (frame["season"] > season - SEASONS_BACK) & (frame["season"] <= season)
    frame = frame[keep.to_numpy()]
    frame = frame.sort_values(["kickoff_utc", "home_team", "away_team"], kind="stable")  # fold assignment order
    n_games = len(frame)
    if n_games < MIN_GAMES:
        return None
    teams = sorted(set(frame["home_team"]) | set(frame["away_team"]))
    idx = {t: i for i, t in enumerate(teams)}
    k = len(teams)
    x = np.zeros((2 * n_games, 2 * k + 1))
    y = np.zeros(2 * n_games)
    h = frame["home_team"].to_numpy()
    a = frame["away_team"].to_numpy()
    hs = frame["home_score"].to_numpy(dtype=float)
    as_ = frame["away_score"].to_numpy(dtype=float)
    for g in range(n_games):
        r = 2 * g
        x[r, idx[h[g]]] = 1.0
        x[r, k + idx[a[g]]] = 1.0
        x[r, 2 * k] = 1.0
        y[r] = hs[g]
        x[r + 1, idx[a[g]]] = 1.0
        x[r + 1, k + idx[h[g]]] = 1.0
        y[r + 1] = as_[g]
    model = RidgeCV(alphas=POINTS_ALPHAS).fit(x, y)
    sd = _holdout_total_sd(x, y, n_games, float(model.alpha_))
    coef = model.coef_
    return {
        "version": 1,
        "intercept": float(model.intercept_),
        "home": float(coef[2 * k]),
        "off": {t: float(coef[idx[t]]) for t in teams},
        "def": {t: float(coef[k + idx[t]]) for t in teams},
        "alpha": float(model.alpha_),
        "n_games": int(n_games),
        "resid_sd_total": sd if math.isfinite(sd) else None,
        "seasons": [int(s) for s in sorted(frame["season"].unique())],
    }


def _holdout_total_sd(x: np.ndarray, y: np.ndarray, n_games: int, alpha: float) -> float:
    """SD of the game-total error on held-out games: each game is predicted by a fit that never saw it.

    In-sample residuals understate how wrong a projection for an unseen game is (the fit already bent toward
    those results), so the "80% range" built on them covers less than 80%. Games are split into CV_FOLDS
    folds by position (both rows of a game stay together); the ridge strength is the one RidgeCV chose.
    """
    fold = np.arange(n_games) % CV_FOLDS
    row_fold = np.repeat(fold, 2)
    resid = np.empty(n_games)
    for f in range(CV_FOLDS):
        test = row_fold == f
        if not test.any():
            continue
        pred = Ridge(alpha=alpha).fit(x[~test], y[~test]).predict(x[test])
        yt = y[test]
        resid[fold == f] = (yt[0::2] + yt[1::2]) - (pred[0::2] + pred[1::2])
    return float(np.std(resid, ddof=1))


def project_total(model: Optional[dict], home: str, away: str) -> Optional[dict]:
    """{home_pts, away_pts, total, total_lo, total_hi} from a stored model dict, else None.

    total_lo / total_hi are the 80 percent range: total plus or minus Z_80 residual SDs.
    """
    if not model:
        return None
    off, dfn = model.get("off") or {}, model.get("def") or {}
    if home not in off or away not in off or home not in dfn or away not in dfn:
        return None
    base = model["intercept"]
    home_pts = base + model["home"] + off[home] + dfn[away]
    away_pts = base + off[away] + dfn[home]
    total = home_pts + away_pts
    sd = model.get("resid_sd_total")
    if sd is None or not all(math.isfinite(v) for v in (home_pts, away_pts, total, sd)):
        return None
    return {"home_pts": home_pts, "away_pts": away_pts, "total": total,
            "total_lo": total - Z_80 * sd, "total_hi": total + Z_80 * sd}
