"""Pooled candidate comparison on the owner's 2023-25 window (NFLM-01, research P3).

Learner notes
-------------
* Candidates are scored on ONE pooled set of games (2023, 2024 and 2025 together), not season by season
  and not on whole-run gate evidence, so two models are always compared on the same games.
* Skill is computed only on games that have a market price, with model and market Brier taken on those
  same games. Accuracy and calibration use every game in the window the model predicted.
* Read first, compute after: the query is one short read, the session is rolled back, and only then does the
  numpy work (including the bootstrap) run, so no transaction is open during compute.
"""
from __future__ import annotations

import math
from typing import Optional, Sequence

import numpy as np
from sqlalchemy import select

from src.lab import metrics
from src.models import BacktestPrediction

CANDIDATE_SEASONS = (2023, 2024, 2025)  # the single definition of the comparison window


def _calibration_error(bins: list[dict]) -> float:
    """Weighted mean |mean_p - frac_pos| over the bins (expected calibration error). NaN when empty."""
    total = sum(b["n"] for b in bins)
    if total == 0:
        return float("nan")
    return float(sum(b["n"] * abs(b["mean_p"] - b["frac_pos"]) for b in bins) / total)


def _load(db, run_id: int, seasons: Sequence[int]) -> list[tuple]:
    rows = db.execute(
        select(BacktestPrediction.season, BacktestPrediction.p_home, BacktestPrediction.p_market,
               BacktestPrediction.y_home_win)
        .where(BacktestPrediction.run_id == run_id, BacktestPrediction.season.in_(tuple(seasons)))
        .order_by(BacktestPrediction.season, BacktestPrediction.week, BacktestPrediction.game_id)
    ).all()
    db.rollback()  # end the read transaction before any compute
    return [tuple(r) for r in rows]


def pooled_metrics(db, run_id: int, seasons: Sequence[int] = CANDIDATE_SEASONS) -> dict:
    """Pooled metrics of one backtest run over `seasons` (default the 2023-25 window)."""
    rows = _load(db, run_id, seasons)
    per_season: dict[int, int] = {int(s): 0 for s in seasons}
    for r in rows:
        per_season[int(r[0])] = per_season.get(int(r[0]), 0) + 1
    n = len(rows)
    out: dict = {"run_id": run_id, "seasons": [int(s) for s in seasons], "n": n,
                 "n_by_season": per_season, "n_with_market": 0, "accuracy": None,
                 "accuracy_ci": [None, None], "brier_model": None, "brier_market": None,
                 "skill": None, "skill_ci": [None, None], "calibration": [],
                 "calibration_error": None}
    if n == 0:
        return out
    p = np.array([r[1] for r in rows], dtype=float)
    pm = np.array([np.nan if r[2] is None else r[2] for r in rows], dtype=float)
    y = np.array([r[3] for r in rows], dtype=float)

    out["accuracy"] = metrics.accuracy(y, p)
    lo, hi = metrics.wilson_interval(int(round(out["accuracy"] * n)), n)
    out["accuracy_ci"] = [lo, hi]
    out["calibration"] = metrics.calibration_bins(y, p)
    ece = _calibration_error(out["calibration"])
    out["calibration_error"] = None if math.isnan(ece) else ece

    common = np.isfinite(pm)
    out["n_with_market"] = int(common.sum())
    if out["n_with_market"]:
        yc, pc, mc = y[common], p[common], pm[common]
        out["brier_model"] = metrics.brier(yc, pc)
        out["brier_market"] = metrics.brier(yc, mc)
        skill = metrics.brier_skill(yc, pc, mc)
        out["skill"] = None if math.isnan(skill) else skill
        ci_lo, ci_hi = metrics.bootstrap_ci(metrics.brier_skill, (yc, pc, mc))
        out["skill_ci"] = [None if math.isnan(ci_lo) else ci_lo, None if math.isnan(ci_hi) else ci_hi]
    else:
        out["brier_model"] = metrics.brier(y, p)
    return out


def _sort_key(m: dict) -> tuple:
    skill = m["skill"] if m["skill"] is not None else float("-inf")
    acc = m["accuracy"] if m["accuracy"] is not None else float("-inf")
    cal = m["calibration_error"] if m["calibration_error"] is not None else float("inf")
    return (-skill, -acc, cal)


def rank_candidates(db, candidates: Sequence[tuple[str, int]],
                    seasons: Sequence[int] = CANDIDATE_SEASONS) -> dict:
    """Rank (model_key, run_id) pairs: Brier skill desc, then accuracy desc, then lower calibration error.

    Returns {"table": [row, ...] best first, "winner": model_key or None}. Equal keys keep the input order.
    """
    rows = []
    for model_key, run_id in candidates:
        m = pooled_metrics(db, run_id, seasons)
        rows.append({"model_key": model_key, **m})
    table = sorted(rows, key=_sort_key)  # sorted() is stable, so ties never raise and keep input order
    for i, row in enumerate(table, start=1):
        row["rank"] = i
    winner: Optional[str] = table[0]["model_key"] if table and table[0]["n"] > 0 else None
    return {"table": table, "winner": winner}
