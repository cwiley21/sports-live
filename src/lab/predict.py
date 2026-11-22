"""The one prediction path, shared by the walk-forward backtest and the live writer (R-12, R-09).

Learner notes
-------------
* A backtest is only a fair preview of the live record if both produce a number with the SAME code. Everything
  that turns features into a probability lives here as small functions with no Session argument, so a backtest
  fold and a live prediction cannot drift apart.
* `fit_json` is the audit trail. The default models are re-fit every week, so a live row stores the exact
  fitted numbers it used (imputer medians, scaler mean and scale, coefficients, intercept) as plain JSON.
  `predict_from_fit_json` rebuilds the probability from those numbers alone: the stored row is enough to audit
  a prediction later, and no serialized Python object is ever stored (T-15-52).
* The blended model nudges the OPENING-line probability toward the matchup model by a weight beta, in
  log-odds space. beta starts at a documented prior and is re-fit by a plain grid search once there are enough
  graded rows. The grid search is a pure function: no new dependency, no randomness.
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Optional, Sequence

import numpy as np
import pandas as pd

from src.lab.baselines.market import no_vig_home  # noqa: F401  (re-exported: one no-vig rule for live and backtest)
from src.lab.defaults import ModelDef
from src.lab.pipelines import PIPELINES
from src.lab.ratings.ridge_unit import RatingFitResult, project_game

P_EPS = 1e-6                       # keeps logit() finite for a probability of exactly 0 or 1
BETA_STEP = 0.05
BETA_GRID = tuple(round(i * BETA_STEP, 2) for i in range(int(round(1.0 / BETA_STEP)) + 1))


def json_safe(value: Any) -> Any:
    """Plain-JSON copy: numpy scalars to Python, NaN and infinity to None (JSONB rejects NaN)."""
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return json_safe(value.tolist())
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, (pd.Timestamp,)) or hasattr(value, "isoformat"):
        return value.isoformat()
    return value


# ---------------------------------------------------------------------------
# pipeline models
# ---------------------------------------------------------------------------

def fit_predict_pipeline(model_def: ModelDef, features: pd.DataFrame, labels, train_mask, test_index):
    """Fit a fresh pipeline on the training rows only; return (p_home for the test rows, fit_json).

    `features` has one row per game and one column per model feature; `labels` is 1 for a home win.
    `train_mask` and `test_index` select rows of `features` (boolean mask or integer positions).
    `fit_json` is plain JSON and is enough to reproduce any prediction (see `predict_from_fit_json`).
    """
    recipe = dict(model_def.recipe)
    builder = PIPELINES[recipe.get("family", "logistic")]
    pipe = builder(l1=bool(recipe.get("l1", False)), C=float(recipe.get("C", 1.0)))
    labels = np.asarray(labels)
    train_pos = _positions(train_mask)
    X_train, y_train = features.iloc[train_pos], labels[train_pos]
    X_test = features.iloc[_positions(test_index)]
    pipe.fit(X_train, y_train)
    p = pipe.predict_proba(X_test)[:, 1]
    return p, pipeline_fit_json(model_def, pipe, list(features.columns), int(len(X_train)))


def _positions(selection) -> np.ndarray:
    """Integer positions for a boolean mask or an index array."""
    arr = np.asarray(selection)
    return np.flatnonzero(arr) if arr.dtype == bool else arr


def pipeline_fit_json(model_def: ModelDef, pipe, feature_names: Sequence[str], n_train: int) -> dict:
    """The fitted numbers of an imputer, scaler and logistic regression as plain floats."""
    model = pipe.named_steps["model"]
    imputer = pipe.named_steps["imputer"]
    scaler = pipe.named_steps["scaler"]
    return json_safe({
        "kind": "pipeline", "family": dict(model_def.recipe).get("family", "logistic"),
        "model_key": model_def.key, "spec_hash": model_def.spec_hash,
        "features": list(feature_names), "n_train": int(n_train),
        "imputer_medians": list(imputer.statistics_), "scaler_mean": list(scaler.mean_),
        "scaler_scale": list(scaler.scale_), "coefficients": list(model.coef_[0]),
        "intercept": float(model.intercept_[0]),
    })


def predict_from_fit_json(fit_json: dict, values: dict) -> float:
    """Rebuild a pipeline prediction from a stored `fit_json` and the row's feature values (an audit helper)."""
    x = []
    for name, med, mean, scale in zip(fit_json["features"], fit_json["imputer_medians"],
                                      fit_json["scaler_mean"], fit_json["scaler_scale"]):
        v = values.get(name)
        v = (0.0 if med is None else float(med)) if v is None or not math.isfinite(float(v)) else float(v)
        s = 1.0 if not scale else float(scale)
        x.append((v - float(mean or 0.0)) / s)
    z = float(fit_json["intercept"]) + sum(c * xi for c, xi in zip(fit_json["coefficients"], x))
    return 1.0 / (1.0 + math.exp(-z))


# ---------------------------------------------------------------------------
# matchup model
# ---------------------------------------------------------------------------

def fit_reference(fit: RatingFitResult) -> dict:
    """Identify the weekly fit used by a matchup prediction."""
    return json_safe({
        "kind": "ridge_epa_matchup", "cutoff_utc": fit.cutoff_utc, "alpha": fit.alpha,
        "n_train_games": fit.n_train_games, "n_games": fit.n_games,
    })


def predict_matchup(fit: Optional[RatingFitResult], home: str, away: str):
    """(p_home, margin, fit_json_reference) from the preloaded weekly fit; (None, None, None) with no projection."""
    if fit is None:
        return None, None, None
    proj = project_game(fit, home, away)
    if proj is None:
        return None, None, None
    reference = {
        **fit_reference(fit),
        # Weekly fits can be replaced. Keep the inputs for this game's margin and
        # probability with the prediction so it can be reproduced without the fit.
        "intercept_points": proj["intercept_points"],
        "contributions": proj["contributions"],
        "win_map": list(fit.win_map),
    }
    return float(proj["p_home"]), float(proj["margin_hat"]), reference


# ---------------------------------------------------------------------------
# blended model
# ---------------------------------------------------------------------------

def _logit(p: float) -> float:
    p = min(max(float(p), P_EPS), 1.0 - P_EPS)
    return math.log(p / (1.0 - p))


def _sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-z))


def predict_blend(p_matchup: float, p_open: float, beta: float) -> float:
    """sigmoid(logit(p_open) + beta * (logit(p_matchup) - logit(p_open))): the opening line, nudged."""
    lo = _logit(p_open)
    return _sigmoid(lo + float(beta) * (_logit(p_matchup) - lo))


def fit_beta(rows: Iterable[tuple]) -> float:
    """Grid search over [0, 1] step 0.05 for the beta with the lowest log loss.

    `rows` holds (y_home_won, p_matchup, p_open). Ties go to the smaller beta (the more market-like choice).
    A pure function: no randomness, no new dependency.
    """
    data = [(float(y), float(pm), float(po)) for y, pm, po in rows]
    if not data:
        raise ValueError("fit_beta needs at least one row")
    best_beta, best_loss = BETA_GRID[0], float("inf")
    for beta in BETA_GRID:
        loss = 0.0
        for y, pm, po in data:
            p = min(max(predict_blend(pm, po, beta), P_EPS), 1.0 - P_EPS)
            loss -= y * math.log(p) + (1.0 - y) * math.log(1.0 - p)
        loss /= len(data)
        if loss < best_loss - 1e-12:
            best_beta, best_loss = beta, loss
    return best_beta
