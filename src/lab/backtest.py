"""Walk-forward backtests of the default NFL game-winner models (R-09, R-11, D-14).

Learner notes
-------------
* A backtest replays history the way it really happened. For each week W of the test period the model only
  sees games that kicked off before W's first kickoff (`walk_forward_folds`), predicts W, and moves on.
* Every prediction is stored next to three baselines so a number always has something to be compared with:
  always-home (the long-run home win rate before that week), Elo (a plain rating system), and the CLOSING
  line from the sportsbooks with the vig removed. The closing line is a benchmark only, never an input.
* Brier skill vs the market is 1 - Brier_model / Brier_market. The 95 percent interval comes from resampling
  games; when it spans zero the honest reading is "no detectable edge over the market".

Session rule (X-1). Phase 13.1 kills a connection that sits idle in a transaction for 60 seconds, and fold
fitting, feature building and bootstrap intervals are CPU work. So `run_backtest` works in three phases:
  1. read: load features, labels, every stored rating fit the folds need, then end the transaction;
  2. compute: the fold loop and the metrics run with NO open transaction and no database read;
  3. write: short transactions (one per season of predictions, and one each for the run's status changes).
`lab_runs` status changes ('running', 'done', 'failed') are each their own short transaction.

Errors stored in `lab_runs.error` are generic strings; the detail goes to the server log only (T-15-43).
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import numpy as np
import pandas as pd
from sqlalchemy import select, text, update

from src.config.settings import settings
from src.lab import metrics, predict
from src.lab.baselines.market import market_margin_from_row, market_prob_from_row
from src.lab.baselines.simple import expanding_home_rate
from src.lab.defaults import ModelDef, NoHistoryError, get_model
from src.lab.pregame.build import build_pregame_features
from src.lab.ratings import store
from src.lab.ratings.ridge_unit import ALPHA_SELECTED, RatingFitResult
from src.lab.walk_forward import Fold, walk_forward_folds
from src.models import BacktestPrediction, LabRun, RatingFit

logger = logging.getLogger(__name__)

KIND = "backtest"
GENERIC_ERROR = "backtest failed; see the server log"
WRITE_CHUNK = 1000                   # rows per INSERT (11 bound parameters each)
_LABEL_SQL = text(
    "SELECT game_id, season, week, kickoff_utc, home_team, away_team, home_score, away_score, "
    "home_moneyline, away_moneyline, home_spread FROM nflverse_games "
    "WHERE season_type = 'REG' AND home_score IS NOT NULL AND away_score IS NOT NULL "
    "AND kickoff_utc IS NOT NULL AND week IS NOT NULL AND season >= :first"
)
_LABEL_COLUMNS = ["game_id", "season", "week", "kickoff_utc", "home_team", "away_team", "home_score",
                  "away_score", "home_moneyline", "away_moneyline", "home_spread"]
TickFn = Callable[[dict], None]


_FORECAST_WEATHER_KEYS = ("wx_temp_f", "wx_wind_mph", "wx_precip_prob")
WEATHER_COVERAGE_MIN = 0.5   # below this share of games with real forecast values, the evidence is flagged


class BacktestError(Exception):
    """A backtest that cannot run for a known, safe-to-show reason (stored in lab_runs.error as written)."""


@dataclass
class _Inputs:
    """Everything the compute phase needs, loaded before the transaction is ended."""
    games: pd.DataFrame            # labeled REG games ordered by kickoff, one row per game
    features: pd.DataFrame         # same row order as `games`, columns = model feature keys
    p_elo: np.ndarray
    p_market: np.ndarray
    market_margin: np.ndarray
    fits: dict                     # (season, week) -> RatingFitResult (matchup models only)
    alphas: list
    first_test: int
    last_season: int
    n_ties: int = 0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# lab_runs bookkeeping: each change is its own short transaction (E14, X-1)
# ---------------------------------------------------------------------------

def _open_run(db, model: ModelDef, run_id: Optional[int], created_by: str, job_id: Optional[int],
              supervised: bool) -> int:
    now = _utcnow()
    spec = model.to_json()
    if run_id is not None:
        row = db.get(LabRun, int(run_id), with_for_update=True, populate_existing=True)
        if row is None or row.model_key != model.key or row.kind != KIND:
            db.rollback()
            raise ValueError("run does not match this backtest")
        if row.status != "queued" or (row.started_at is not None) != supervised:
            db.rollback()
            raise ValueError("run is not available for a new attempt")
        row.status, row.started_at, row.finished_at, row.error = "running", now, None, None
        row.spec_json, row.spec_hash = spec, model.spec_hash
        if row.created_by is None:
            row.created_by = created_by
        if row.job_id is None:
            row.job_id = job_id
    else:
        row = LabRun(kind=KIND, model_key=model.key, spec_json=spec, spec_hash=model.spec_hash,
                     status="running", started_at=now, created_by=created_by, job_id=job_id)
        db.add(row)
    db.flush()
    rid = int(row.id)
    db.commit()
    return rid


_DISCARD_PREDICTIONS_SQL = text("DELETE FROM lab_run_predictions WHERE run_id = :rid")


def discard_run_predictions(db, run_id: int) -> int:
    """Delete a run's lab_run_predictions (no commit). A run that did not finish 'done' keeps none of them.

    Spec runs write predictions one season per transaction, so a run that fails or is killed part way would
    otherwise leave half a backtest attached to a failed run. The table is mutable (only the live and model
    version tables are insert-only).
    """
    return int(db.execute(_DISCARD_PREDICTIONS_SQL, {"rid": int(run_id)}).rowcount or 0)


def _close_run(db, run_id: int, status: str, *, metrics_json: Optional[dict] = None,
               error: Optional[str] = None) -> None:
    if status != "done":
        discard_run_predictions(db, run_id)   # same transaction as the status change
    db.execute(update(LabRun).where(LabRun.id == run_id).values(
        status=status, metrics_json=metrics_json, error=error, finished_at=_utcnow()))
    db.commit()


# ---------------------------------------------------------------------------
# read phase
# ---------------------------------------------------------------------------

def _load_inputs(db, model: ModelDef, first_test: int, last_season: Optional[int], rating_min_plays: int) -> _Inputs:
    first_label = int(model.first_train_season or first_test)
    first_label = min(first_label, first_test)
    rows = db.execute(_LABEL_SQL, {"first": first_label}).fetchall()
    db.commit()  # X-1: end the read transaction before any pandas work
    games = pd.DataFrame([tuple(r) for r in rows], columns=_LABEL_COLUMNS)
    if games.empty:
        raise BacktestError("no completed regular-season games are stored")
    margin = games["home_score"].astype(float) - games["away_score"].astype(float)
    n_ties = int((margin == 0).sum())
    games = games[margin != 0].copy()  # a tie has no home win or loss; it is left out of labels and training
    games["kickoff_utc"] = pd.to_datetime(games["kickoff_utc"], utc=True)
    games = games.sort_values(["kickoff_utc", "game_id"], kind="stable").reset_index(drop=True)
    last = int(games["season"].max()) if last_season is None else int(last_season)
    games = games[games["season"] <= last].reset_index(drop=True)
    if games.empty or int(games["season"].max()) < first_test:
        raise BacktestError("no completed games in the test period")

    # features for every game the folds will touch; games before the test period only train pipelines
    start = first_test if model.kind == "matchup" else min(first_label, first_test)
    wanted = games.loc[games["season"] >= start, "game_id"].tolist()
    keys = list(dict.fromkeys(("elo_diff",) + tuple(model.feature_keys)))
    feats, _ = build_pregame_features(db, game_ids=wanted, feature_keys=keys, fit_missing=True,
                                      rating_min_plays=rating_min_plays)  # ends its read transaction
    feats = feats.reindex(games["game_id"])
    features = feats[list(model.feature_keys)].reset_index(drop=True).astype(float)
    elo_diff = feats["elo_diff"].to_numpy(dtype=float)
    p_elo = 1.0 / (1.0 + 10.0 ** (-elo_diff / 400.0))  # elo_diff already includes home field
    p_market = np.array([np.nan if (p := market_prob_from_row(r)) is None else p
                         for r in games.itertuples(index=False)], dtype=float)
    mkt_margin = np.array([np.nan if (m := market_margin_from_row(r)) is None else m
                           for r in games.itertuples(index=False)], dtype=float)

    # every stored fit the folds need, loaded now so the fold loop never reads the database. Only a CURRENT fit
    # counts (same alpha and week cutoff as the registry recipe, the check the feature builder uses): when a
    # refit was impossible the stale row stays in the table, and a matchup fold must not score from it (WR-02).
    stored = db.execute(select(RatingFit.id, RatingFit.season, RatingFit.week, RatingFit.alpha,
                               RatingFit.cutoff_utc).where(
        RatingFit.sport == store.SPORT, RatingFit.kind == store.KIND, RatingFit.season >= start)).all()
    current_ids: dict = {}
    for r in stored:
        cutoff = store.week_cutoff(db, int(r.season), int(r.week))
        if cutoff is not None and store.same_fit_config(r.alpha, r.cutoff_utc, ALPHA_SELECTED, cutoff):
            current_ids[(int(r.season), int(r.week))] = (int(r.id), float(r.alpha))
    fits: dict = {}
    if model.kind == "matchup":
        pairs = {(int(s), int(w)) for s, w in zip(games["season"], games["week"]) if s >= first_test}
        for pair in sorted(pairs):
            if pair in current_ids:
                fits[pair] = store.load_fit(db, current_ids[pair][0])
    alphas = sorted({a for _, a in current_ids.values()})
    db.commit()
    if n_ties:
        logger.info("backtest %s: %d tied games left out", model.key, n_ties)
    inputs = _Inputs(games=games, features=features, p_elo=p_elo, p_market=p_market,
                     market_margin=mkt_margin, fits=fits, alphas=alphas, first_test=first_test,
                     last_season=int(games["season"].max()), n_ties=n_ties)
    return inputs


# ---------------------------------------------------------------------------
# compute phase: no Session, no database
# ---------------------------------------------------------------------------

def _fit_predict_pipeline(model: ModelDef, features: pd.DataFrame, labels: np.ndarray, train_idx: np.ndarray,
                          test_idx: np.ndarray):
    """Fit a fresh pipeline on the training rows only; return (p_home for the test rows, fit_json).

    The fitting itself is `predict.fit_predict_pipeline`, the same function the live writer calls (plan 10).
    """
    return predict.fit_predict_pipeline(model, features, labels, train_idx, test_idx)


def _predict_matchup(fit: Optional[RatingFitResult], test_games: pd.DataFrame):
    """(p_home, margin) per test game from the preloaded weekly fit; NaN where the fit has no projection."""
    p = np.full(len(test_games), np.nan)
    m = np.full(len(test_games), np.nan)
    if fit is None:
        return p, m
    for i, r in enumerate(test_games.itertuples(index=False)):
        p_home, margin, _ = predict.predict_matchup(fit, r.home_team, r.away_team)
        if p_home is not None:
            p[i], m[i] = p_home, margin
    return p, m


def _run_folds(model: ModelDef, inp: _Inputs, *, min_train_rows: int, tick: Optional[TickFn]):
    g = inp.games
    y_win = (g["home_score"] > g["away_score"]).astype(int).to_numpy()
    y_margin = (g["home_score"] - g["away_score"]).astype(float).to_numpy()
    season = g["season"].to_numpy()
    out = {k: [] for k in ("pos", "p", "margin", "p_const")}
    skipped_folds = skipped_rows = n_folds = 0
    last_fit_info: Optional[dict] = None

    for fold in walk_forward_folds(g, inp.first_test, inp.last_season):
        n_folds += 1
        train_idx = fold.train_idx
        info = {"season": fold.season, "week": fold.week, "cutoff": fold.cutoff, "n_train": 0,
                "train_min_season": None, "train_max_kickoff": None, "n_test": int(len(fold.test_idx))}
        p_const = expanding_home_rate(y_win[train_idx])  # every game before the cutoff, as-of
        test = g.iloc[fold.test_idx]

        if model.kind == "matchup":
            fit = inp.fits.get((fold.season, fold.week))
            if fit is not None and pd.Timestamp(fit.cutoff_utc) > fold.cutoff:
                raise BacktestError("a stored rating fit is newer than its fold")  # would be a leak
            p, margin = _predict_matchup(fit, test)
        else:
            train_idx = train_idx[season[train_idx] >= (model.first_train_season or 0)]
            info["n_train"] = int(len(train_idx))
            if len(train_idx):
                info["train_min_season"] = int(season[train_idx].min())
                info["train_max_kickoff"] = g["kickoff_utc"].iloc[train_idx].max()
            if len(train_idx) < min_train_rows or len(np.unique(y_win[train_idx])) < 2:
                skipped_folds += 1
                if tick:
                    tick(info)
                continue
            p, fit_json = _fit_predict_pipeline(model, inp.features, y_win, train_idx, fold.test_idx)
            margin = np.full(len(p), np.nan)
            last_fit_info = {"season": fold.season, "week": fold.week, "n_train": int(len(train_idx)),
                             "features": list(inp.features.columns),
                             "coefficients": [float(c) for c in fit_json["coefficients"]],
                             "intercept": float(fit_json["intercept"])}
        keep = np.isfinite(p)
        skipped_rows += int((~keep).sum())
        out["pos"].extend(fold.test_idx[keep].tolist())
        out["p"].extend(p[keep].tolist())
        out["margin"].extend(margin[keep].tolist())
        out["p_const"].extend([p_const] * int(keep.sum()))
        if tick:
            tick(info)
    return out, y_win, y_margin, {"n_folds": n_folds, "skipped_folds": skipped_folds,
                                  "skipped_rows": skipped_rows, "final_fit": last_fit_info}


def _clean(value: Any) -> Any:
    """JSON-safe copy: numpy scalars to Python, NaN and infinity to None (JSONB rejects NaN)."""
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, np.ndarray):
        return _clean(value.tolist())
    if isinstance(value, (np.floating, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    return value


def _summaries(model: ModelDef, inp: _Inputs, out: dict, y_win: np.ndarray, y_margin: np.ndarray, stats: dict,
               *, alpha_note: list, elapsed: float) -> dict:
    pos = np.asarray(out["pos"], dtype=int)
    if len(pos) == 0:
        raise BacktestError("the backtest produced no predictions")
    g = inp.games.iloc[pos].reset_index(drop=True)
    y = y_win[pos]
    p = np.asarray(out["p"], dtype=float)
    p_mkt, p_elo = inp.p_market[pos], inp.p_elo[pos]
    p_const = np.asarray(out["p_const"], dtype=float)

    overall = metrics.summarize_binary(y, p, p_market=p_mkt, p_elo=p_elo, p_const=p_const)
    both = np.isfinite(p_mkt)  # the same games for the model and every baseline: an apples-to-apples table
    common = metrics.summarize_binary(y[both], p[both], p_market=p_mkt[both], p_elo=p_elo[both],
                                      p_const=p_const[both]) if both.any() else None
    by_season = {}
    for s in sorted(g["season"].unique()):
        m = (g["season"] == s).to_numpy()
        by_season[str(int(s))] = metrics.summarize_binary(y[m], p[m], p_market=p_mkt[m], p_elo=p_elo[m],
                                                          p_const=p_const[m])
    correct = int(y.sum())
    lo, hi = metrics.wilson_interval(correct, len(y))
    # share of backtested games where each model input had a real (non-NaN) value; a NaN column is imputed
    # to a constant, so low coverage means the backtest says little about that feature
    feature_coverage = {k: float(np.isfinite(inp.features[k].to_numpy(dtype=float)[pos]).mean())
                        for k in model.feature_keys}
    result = {
        "model_key": model.key, "variant": model.variant, "spec_hash": model.spec_hash,
        "n_predictions": int(len(pos)), "n_folds": stats["n_folds"], "skipped_folds": stats["skipped_folds"],
        "skipped_rows": stats["skipped_rows"], "n_ties_excluded": inp.n_ties,
        "first_test_season": int(g["season"].min()), "last_test_season": int(g["season"].max()),
        "skill_vs_market": overall["skill_vs_market"], "skill_ci": overall["skill_ci"],
        "n_common": overall["n_common"], "skill_ci_includes_zero": overall["skill_ci_includes_zero"],
        "overall": overall, "common": common, "by_season": by_season,
        "always_home": {"accuracy": correct / len(y), "accuracy_ci": [lo, hi], "n": int(len(y))},
        "alpha": alpha_note[0] if len(alpha_note) == 1 else alpha_note,
        "final_fit": stats["final_fit"], "elapsed_seconds": round(elapsed, 2),
        "note": "closing-line market is a benchmark only, never a feature",
        "feature_coverage": feature_coverage,
    }
    forecast = [k for k in model.feature_keys if k in _FORECAST_WEATHER_KEYS]
    if forecast and max(feature_coverage[k] for k in forecast) < WEATHER_COVERAGE_MIN:
        share = max(feature_coverage[k] for k in forecast)
        result["weather_evidence"] = (
            f"forecast weather had real values for at most {share:.0%} of the backtested games (only forecasts "
            "captured live at T-24h or T-3h count). The missing values are imputed to a constant, so this "
            "backtest does not measure what weather adds.")
    if model.kind == "matchup":
        result["mae_vs_market_spread"] = metrics.mae_vs_market_spread(
            y_margin[pos], np.asarray(out["margin"], dtype=float), inp.market_margin[pos])
    return _clean(result), g, y, y_margin[pos], p, np.asarray(out["margin"], dtype=float), p_mkt, p_elo, p_const


# ---------------------------------------------------------------------------
# write phase
# ---------------------------------------------------------------------------

def _write_predictions(db, run_id: int, g: pd.DataFrame, y: np.ndarray, y_margin: np.ndarray, p: np.ndarray,
                       margin: np.ndarray, p_mkt: np.ndarray, p_elo: np.ndarray, p_const: np.ndarray) -> int:
    def num(x):
        return None if x is None or not math.isfinite(float(x)) else float(x)

    written = 0
    for s in sorted(g["season"].unique()):
        idx = np.flatnonzero((g["season"] == s).to_numpy())
        rows = [{
            "run_id": run_id, "game_id": str(g["game_id"].iloc[i]), "season": int(g["season"].iloc[i]),
            "week": int(g["week"].iloc[i]), "kickoff_utc": g["kickoff_utc"].iloc[i].to_pydatetime(),
            "p_home": float(p[i]), "pred_margin": num(margin[i]), "y_home_win": int(y[i]),
            "y_home_margin": float(y_margin[i]), "p_market": num(p_mkt[i]), "p_elo": num(p_elo[i]),
            "p_const": num(p_const[i]),
        } for i in idx]
        for start in range(0, len(rows), WRITE_CHUNK):
            chunk = rows[start:start + WRITE_CHUNK]
            stmt = BacktestPrediction.__table__.insert().values(chunk)
            written += db.execute(stmt).rowcount or 0
        db.commit()  # one short transaction per season
    return written


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def run_backtest(db, model_key: str, *, first_test_season: Optional[int] = None, last_season: Optional[int] = None,
                 rating_min_plays: int = 5000, min_train_rows: Optional[int] = None, run_id: Optional[int] = None,
                 created_by: str = "cli", job_id: Optional[int] = None, tick: Optional[TickFn] = None,
                 supervised: bool = False) -> int:
    """Run one walk-forward backtest and return its lab_runs id.

    `created_by` is 'cli' for command-line runs; the provider_jobs handler path passes 'job' and the job's
    id (E14). `tick` is called after every fold with a small dict (season, week, cutoff, n_train,
    train_min_season, train_max_kickoff, n_test); it never receives rows or secrets.
    Raises NoHistoryError for the blended model before any lab_runs row exists.
    """
    model = get_model(model_key)
    if model.live_only or model.kind == "blend":
        raise NoHistoryError(f"{model.key} has no historical opening lines, so it cannot be backtested (R-08)")
    if model.sport != "nfl":
        from src.lab.nba.backtest import run_nba_backtest  # lazy: keeps the NFL import graph unchanged
        return run_nba_backtest(db, model, first_test_season=first_test_season, last_season=last_season,
                                min_train_rows=min_train_rows, run_id=run_id, created_by=created_by,
                                job_id=job_id, tick=tick, supervised=supervised)
    floor = model.first_test_season or 0
    first_test = max(int(first_test_season or settings.lab_backtest_first_test_season), floor)

    rid = _open_run(db, model, run_id, created_by, None if job_id is None else int(job_id), supervised)
    started = time.monotonic()
    try:
        inp = _load_inputs(db, model, first_test, last_season, rating_min_plays)  # read phase; ends with a commit
        db.rollback()  # defensive: nothing may be open from here until the write phase
        out, y_win, y_margin, stats = _run_folds(model, inp, min_train_rows=100 if min_train_rows is None else min_train_rows,
                                                  tick=tick)
        alpha_note = [float(a) for a in inp.alphas]
        summary, *arrays = _summaries(model, inp, out, y_win, y_margin, stats,
                                      alpha_note=alpha_note, elapsed=time.monotonic() - started)
        _write_predictions(db, rid, *arrays)
        summary["elapsed_seconds"] = round(time.monotonic() - started, 2)
        _close_run(db, rid, "done", metrics_json=summary)
    except BacktestError as exc:
        db.rollback()
        _close_run(db, rid, "failed", error=str(exc)[:200])
        raise
    except Exception:
        db.rollback()
        logger.exception("lab backtest %s run %s failed", model.key, rid)
        _close_run(db, rid, "failed", error=GENERIC_ERROR)
        raise
    return rid
