"""Metrics every Phase 15 backtest and live track record is scored with (R-09, D-14).

Learner notes
-------------
* Brier score = mean((p - outcome)^2). Lower is better and it punishes confident misses.
* Brier skill vs market = 1 - Brier_model / Brier_market. Positive means the model beat the market.
* Log loss punishes confident misses even harder than Brier (a 99% pick that loses costs a lot).
* A calibration table checks whether "70%" games win about 70% of the time.
* Bootstrap CI: resample the GAMES with replacement thousands of times, recompute the statistic each
  time, and read the 2.5th and 97.5th percentiles. It shows how much a 272-game season can fool you.
  If the interval includes zero, the honest reading is "no detectable edge", and the UI must say so.

`y` is 1 when the home team won, else 0. Probabilities are the home win probability. Arrays that may
have gaps (for example games with no closing line) use NaN for missing values.
"""
from __future__ import annotations

import math
from typing import Callable, Optional, Sequence

import numpy as np
from sklearn.calibration import calibration_curve

BOOTSTRAP_N = 2000
BOOTSTRAP_SEED = 20261113
LOG_LOSS_EPS = 1e-15
CI_PERCENTILES = (2.5, 97.5)
WILSON_Z = 1.96


def _arr(x) -> np.ndarray:
    return np.asarray(x, dtype=float)


def brier(y, p) -> float:
    y, p = _arr(y), _arr(p)
    return float(np.mean((p - y) ** 2))


def log_loss_clipped(y, p) -> float:
    y = _arr(y)
    p = np.clip(_arr(p), LOG_LOSS_EPS, 1.0 - LOG_LOSS_EPS)
    return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))


def accuracy(y, p) -> float:
    """Share of games where the side with p >= 0.5 won. An exact 0.5 is a home pick."""
    y, p = _arr(y), _arr(p)
    return float(np.mean((p >= 0.5).astype(float) == y))


def calibration_bins(y, p, n_bins: int = 10) -> list[dict]:
    """Non-empty bins as {lo, hi, n, mean_p, frac_pos}, equal-width over [0, 1].

    Means come from sklearn's `calibration_curve`. Counts use the same binning rule it applies
    internally (searchsorted on the inner edges, so a value exactly on an edge falls in the lower bin);
    `numpy.histogram` would put edge values in the upper bin and misalign the two, so counts use
    `numpy.bincount` on those same bin ids instead.
    """
    y, p = _arr(y), _arr(p)
    if y.size == 0:
        return []
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    counts = np.bincount(np.searchsorted(edges[1:-1], p), minlength=n_bins)
    frac_pos, mean_p = calibration_curve(y, p, n_bins=n_bins, strategy="uniform", pos_label=1)
    filled = np.flatnonzero(counts)
    if len(filled) != len(frac_pos):  # cannot happen while both use the same binning rule
        raise RuntimeError("calibration bin alignment")
    return [
        {"lo": float(edges[i]), "hi": float(edges[i + 1]), "n": int(counts[i]),
         "mean_p": float(mp), "frac_pos": float(fp)}
        for i, mp, fp in zip(filled, mean_p, frac_pos)
    ]


def brier_skill(y, p_model, p_market) -> float:
    """1 - Brier_model / Brier_market. Positive = the model beats the market. NaN if the market is perfect."""
    b_market = brier(y, p_market)
    if b_market == 0.0:
        return float("nan")
    return 1.0 - brier(y, p_model) / b_market


def _cluster_sampler(groups, size: int) -> Callable[[np.random.Generator], np.ndarray]:
    """Index sampler that draws whole clusters with replacement (as many clusters as there are) and returns
    every row of each drawn cluster."""
    labels = np.asarray(groups)
    if len(labels) != size:
        raise ValueError("groups must have one label per row")
    _, codes = np.unique(labels.astype(str), return_inverse=True)
    order = np.argsort(codes, kind="stable")
    lens = np.bincount(codes)
    starts = np.concatenate([[0], np.cumsum(lens)[:-1]])
    k = len(lens)

    def draw(rng: np.random.Generator) -> np.ndarray:
        pick = rng.integers(0, k, k)
        n_rows = lens[pick]
        offsets = np.repeat(np.cumsum(n_rows) - n_rows, n_rows)
        return order[np.repeat(starts[pick], n_rows) + np.arange(int(n_rows.sum())) - offsets]

    return draw


def bootstrap_ci(stat_fn: Callable[..., float], arrays: Sequence, n: int = BOOTSTRAP_N,
                 seed: int = BOOTSTRAP_SEED, groups=None) -> tuple[float, float]:
    """95% percentile interval of `stat_fn(*arrays)` resampling GAME indices with replacement.

    The same index set is applied to every array, so a game's outcome and its probabilities stay
    together. The generator is seeded, so the interval is reproducible (T-15-22).

    `groups` (one label per row, optional) makes it a cluster bootstrap: whole groups are resampled. Player
    targets pass the game id, because player-games in one game share its pace and script and are not
    independent; resampling them one by one makes the interval too narrow.
    """
    data = [_arr(a) for a in arrays]
    size = len(data[0]) if data else 0
    if size == 0:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(seed)
    draw = (lambda r: r.integers(0, size, size)) if groups is None else _cluster_sampler(groups, size)
    stats = np.empty(n)
    for i in range(n):
        idx = draw(rng)
        stats[i] = stat_fn(*[a[idx] for a in data])
    if np.all(np.isnan(stats)):
        return (float("nan"), float("nan"))
    lo, hi = np.nanpercentile(stats, CI_PERCENTILES)
    return (float(lo), float(hi))


def wilson_interval(k: int, n: int, z: float = WILSON_Z) -> tuple[Optional[float], Optional[float]]:
    """Wilson score interval for k successes in n tries ((None, None) when n is 0)."""
    if n <= 0:
        return (None, None)
    phat = k / n
    denom = 1.0 + z * z / n
    centre = (phat + z * z / (2 * n)) / denom
    half = z * math.sqrt(phat * (1 - phat) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def mae_vs_market_spread(y_margin, pred_margin, market_margin) -> dict:
    """Mean absolute error of predicted home margin vs the market's implied margin, on games with all three."""
    y, pm, mk = _arr(y_margin), _arr(pred_margin), _arr(market_margin)
    ok = np.isfinite(y) & np.isfinite(pm) & np.isfinite(mk)
    n = int(ok.sum())
    if n == 0:
        return {"n_common": 0, "mae_model": None, "mae_market": None, "mae_diff": None}
    mae_model = float(np.mean(np.abs(pm[ok] - y[ok])))
    mae_market = float(np.mean(np.abs(mk[ok] - y[ok])))
    return {"n_common": n, "mae_model": mae_model, "mae_market": mae_market,
            "mae_diff": mae_model - mae_market}  # negative = model closer than the market


def _scores(y: np.ndarray, p: np.ndarray) -> Optional[dict]:
    ok = np.isfinite(p) & np.isfinite(y)
    n = int(ok.sum())
    if n == 0:
        return None
    yy, pp = y[ok], p[ok]
    correct = int(((pp >= 0.5).astype(float) == yy).sum())
    lo, hi = wilson_interval(correct, n)
    return {"n": n, "brier": brier(yy, pp), "log_loss": log_loss_clipped(yy, pp),
            "accuracy": correct / n, "accuracy_ci": [lo, hi]}


def summarize_binary(y, p_model, *, p_market=None, p_elo=None, p_const=None,
                     n_bootstrap: int = BOOTSTRAP_N, seed: int = BOOTSTRAP_SEED) -> dict:
    """Score a model and each baseline, plus skill vs the market with a bootstrap interval.

    Every entry has {n, brier, log_loss, accuracy, accuracy_ci}; a baseline given as None (or with no
    usable rows) comes back as None. Skill is computed only on `n_common` games where model and market
    both exist. `skill_ci_includes_zero` is True when the interval spans zero (no detectable edge).
    """
    y = _arr(y)
    pm = _arr(p_model)
    out: dict = {"model": _scores(y, pm)}
    for name, p in (("market", p_market), ("elo", p_elo), ("const", p_const)):
        out[name] = None if p is None else _scores(y, _arr(p))
    have = np.isfinite(pm) & np.isfinite(y)
    out["calibration"] = calibration_bins(y[have], pm[have]) if have.any() else []

    out.update(skill_vs_market=None, skill_ci=None, n_common=0, skill_ci_includes_zero=None)
    if p_market is not None:
        pk = _arr(p_market)
        common = have & np.isfinite(pk)
        out["n_common"] = int(common.sum())
        if out["n_common"]:
            yc, pmc, pkc = y[common], pm[common], pk[common]
            out["skill_vs_market"] = brier_skill(yc, pmc, pkc)
            lo, hi = bootstrap_ci(brier_skill, (yc, pmc, pkc), n=n_bootstrap, seed=seed)
            out["skill_ci"] = [lo, hi]
            out["skill_ci_includes_zero"] = None if math.isnan(lo) else bool(lo <= 0.0 <= hi)
    return out


# ---------------------------------------------------------------------------
# continuous targets (margin, total points): errors are in points, never Brier scores
# ---------------------------------------------------------------------------

def _mae_diff(y, yhat, base) -> float:
    return float(np.mean(np.abs(yhat - y)) - np.mean(np.abs(base - y)))


def _point_scores(y: np.ndarray, p: np.ndarray) -> Optional[dict]:
    ok = np.isfinite(y) & np.isfinite(p)
    n = int(ok.sum())
    if n == 0:
        return None
    err = p[ok] - y[ok]
    return {"n": n, "mae": float(np.mean(np.abs(err))), "rmse": float(math.sqrt(np.mean(err ** 2)))}


def summarize_regression(y, y_hat, baselines: Optional[dict] = None, n_bootstrap: int = BOOTSTRAP_N,
                         seed: int = BOOTSTRAP_SEED, groups=None) -> dict:
    """Score a continuous model against comparable baselines, all in the target's own units (points).

    `baselines` maps a name to an array of baseline predictions (NaN where none exists). Returns
    {"model": {n, mae, rmse, r2_vs_train_mean}, "baselines": {name: {n, mae, rmse} or None},
    "vs_baseline": {name: {n_common, mae_diff, ci} or None}}. `mae_diff` is the model's MAE minus the
    baseline's MAE on the rows both have (negative means the model is closer); `ci` is a seeded bootstrap
    95 percent interval of that difference. R2 compares squared error to the "train_mean" baseline when one is
    given (else the mean of y); it is None when that baseline has zero error. Empty or constant input
    never raises. `groups` (one label per row) switches the intervals to a cluster bootstrap over those labels.
    """
    y, yh = _arr(y), _arr(y_hat)
    labels = None if groups is None else np.asarray(groups)
    baselines = baselines or {}
    base = {name: _arr(b) for name, b in baselines.items()}
    model = _point_scores(y, yh)
    r2 = None
    if model is not None:
        ok = np.isfinite(y) & np.isfinite(yh)
        ref = base.get("train_mean")
        ref = np.full(len(y), float(np.mean(y[ok]))) if ref is None else ref
        use = ok & np.isfinite(ref)
        sse_ref = float(np.sum((ref[use] - y[use]) ** 2)) if use.any() else 0.0
        if sse_ref > 0.0:
            r2 = 1.0 - float(np.sum((yh[use] - y[use]) ** 2)) / sse_ref
        model = {**model, "r2_vs_train_mean": r2}
    out: dict = {"model": model, "baselines": {}, "vs_baseline": {}}
    for name, b in base.items():
        out["baselines"][name] = _point_scores(y, b)
        common = np.isfinite(y) & np.isfinite(yh) & np.isfinite(b)
        n = int(common.sum())
        if n == 0:
            out["vs_baseline"][name] = None
            continue
        yc, hc, bc = y[common], yh[common], b[common]
        lo, hi = bootstrap_ci(_mae_diff, (yc, hc, bc), n=n_bootstrap, seed=seed,
                              groups=None if labels is None else labels[common])
        out["vs_baseline"][name] = {"n_common": n, "mae_diff": _mae_diff(yc, hc, bc),
                                    "ci": [lo, hi]}
    return out
