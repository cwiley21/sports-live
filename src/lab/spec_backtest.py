"""Spec-driven walk-forward backtest engine (plan 15.1-16, LAB-151-03, -04, -05).

Learner notes
-------------
* `run_spec_backtest(db, run_id)` takes a queued `lab_runs` row whose `spec_json` is an ExperimentSpec, checks the
  spec is still valid, and replays history week by week: for each block it fits a fresh pipeline on games that
  finished before the block's `training_bound`, predicts the block, then moves on. Nothing is shuffled, and the
  closing line is a benchmark only, never a feature (adapters keep it outside the feature frame).
* A binary target (home_win) is scored with Brier skill against the market. A continuous target (home_margin,
  total_points) is scored in points with MAE, RMSE and R2 against a training-set mean and, where a stored line
  exists, the market margin or total. Those are errors in points, never Brier scores.
* Session rule (X-1), same as the default backtests: a short transaction to begin the run, a read phase through
  the adapter, a compute phase with no open transaction, then short write transactions.

Public interface (later plans import it): run_spec_backtest, RESULTS_VERSION.
"""
from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
import pandas as pd

from src.lab import metrics
from src.lab import serialize
from src.lab.availability import training_bound
from src.lab.interpret import GAIN_METHOD, LINEAR_METHOD, explain_model
from src.lab.interpret import calibration_table as interpret_calibration
from src.lab.adapters import AdapterData, get_adapter
from src.lab.backtest import GENERIC_ERROR, WRITE_CHUNK, BacktestError, TickFn, _clean, _close_run
from src.lab.baselines.simple import expanding_home_rate
from src.lab.pipelines import build_pipeline
from src.lab.pregame.catalog import CATALOG
from src.lab.spec import ENTITY_CATALOGS, FIRST_TRAIN, TARGETS, SpecError, validate_spec
from src.lab.walk_forward import walk_forward_folds
from src.models import LabRun, LabRunPrediction

import src.lab.nba.adapter  # noqa: F401,E402  (registers the NBA game adapter)
import src.lab.pregame.nfl_adapter  # noqa: F401,E402  (registers the NFL game adapter)
import src.lab.players  # noqa: F401,E402  (registers the player catalog and the player adapters)

logger = logging.getLogger(__name__)

RESULTS_VERSION = 2
KIND = "backtest"
MSG_INVALID = "the experiment is no longer valid"
MSG_HASH = "the experiment does not match its stored hash"
MSG_NO_ADAPTER = "this sport and target are not available"
MSG_EMPTY = "no completed games in the test period"
MSG_NO_PREDICTIONS = "the backtest produced no predictions"
MSG_FEW_OPENING = "too few games with an opening line"
MSG_FEW_PROP_LINES = "too few player games with a prop line"
MIN_PLAYER_LINE_ROWS = 100     # a blended player spec needs at least this many player games with a prop line
MIN_BLENDED_ROWS = 50          # a blended spec needs at least this many games with an opening-line value
MAX_FOLD_ROWS = 400            # more folds than this are summarized per season in metrics_json
REPLAY_SAMPLE = 200            # training rows used to prove the artifact replays the fitted pipeline


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# lab_runs bookkeeping: each change is its own short transaction (X-1)
# ---------------------------------------------------------------------------

def _open(db, run_id: int, supervised: bool) -> tuple[int, Any, str]:
    """queued -> running (same rules as backtest._open_run); returns (id, spec_json, stored spec_hash)."""
    row = db.get(LabRun, int(run_id), with_for_update=True, populate_existing=True)
    if row is None or row.kind != KIND:
        db.rollback()
        raise ValueError("run does not match this backtest")
    if row.status != "queued" or (row.started_at is not None) != supervised:
        db.rollback()
        raise ValueError("run is not available for a new attempt")
    row.status, row.started_at, row.finished_at, row.error = "running", _utcnow(), None, None
    spec_json, spec_hash = row.spec_json, row.spec_hash
    db.flush()
    rid = int(row.id)
    db.commit()
    return rid, spec_json, spec_hash


# ---------------------------------------------------------------------------
# compute phase
# ---------------------------------------------------------------------------

def _fit_predict(spec, kind: str, X: pd.DataFrame, y: np.ndarray, train_idx: np.ndarray, test_idx: np.ndarray):
    pipe = build_pipeline(spec.model_type, dict(spec.params), kind)
    yt = y[train_idx].astype(int) if kind == "binary" else y[train_idx].astype(float)
    pipe.fit(X.iloc[train_idx], yt)
    if kind == "binary":
        return pipe.predict_proba(X.iloc[test_idx])[:, 1]
    return np.asarray(pipe.predict(X.iloc[test_idx]), dtype=float)


def _run_folds(spec, kind: str, data: AdapterData, first_test: int, *, min_train_rows: int,
               tick: Optional[TickFn]):
    rows, X = data.rows, data.features
    y = rows["y"].to_numpy(dtype=float)
    season = rows["season"].to_numpy()
    frame = pd.DataFrame({"season": season, "week": rows["block"].to_numpy(),
                          "kickoff_utc": pd.to_datetime(rows["kickoff_utc"], utc=True).reset_index(drop=True)})
    first_train = FIRST_TRAIN[spec.sport]
    last = int(season.max()) if spec.last_season is None else int(spec.last_season)

    pos: list[int] = []
    pred: list[float] = []
    base: list[float] = []
    folds: list[dict] = []
    # materialized so every progress tick can carry folds_total (folds are index arrays; a few hundred at most)
    fold_list = list(walk_forward_folds(frame, first_test, last))
    total = len(fold_list)
    for fold in fold_list:
        train_idx = fold.train_idx[season[fold.train_idx] >= first_train]
        info = {"season": int(fold.season), "block": int(fold.week), "cutoff": fold.cutoff.isoformat(),
                "n_train": int(len(train_idx)), "n_test": int(len(fold.test_idx)), "status": "ok"}
        if len(train_idx) < min_train_rows or (kind == "binary" and len(np.unique(y[train_idx])) < 2):
            info["status"] = "skipped"
        else:
            p = _fit_predict(spec, kind, X, y, train_idx, fold.test_idx)
            const = expanding_home_rate(y[train_idx]) if kind == "binary" else float(np.mean(y[train_idx]))
            keep = np.isfinite(p)
            pos.extend(fold.test_idx[keep].tolist())
            pred.extend(p[keep].tolist())
            base.extend([const] * int(keep.sum()))
        folds.append(info)
        if tick:
            tick({**info, "folds_total": total})
    return np.asarray(pos, dtype=int), np.asarray(pred, dtype=float), np.asarray(base, dtype=float), folds


def _fold_records(folds: list) -> tuple[list, bool]:
    """Every fold as a small dict; above MAX_FOLD_ROWS they are summarized per season instead."""
    if len(folds) <= MAX_FOLD_ROWS:
        return [dict(f) for f in folds], False
    per: dict = {}
    for f in folds:
        row = per.setdefault(f["season"], {"season": f["season"], "n_folds": 0, "n_ok": 0, "n_skipped": 0,
                                           "n_test": 0, "n_train_max": 0})
        row["n_folds"] += 1
        row["n_ok" if f["status"] == "ok" else "n_skipped"] += 1
        row["n_test"] += f["n_test"]
        row["n_train_max"] = max(row["n_train_max"], f["n_train"])
    return [per[k] for k in sorted(per)], True


def _blended_filter(spec, data: AdapterData) -> AdapterData:
    """Keep only rows that have every market feature value; report the coverage (blended specs only).

    Game targets read the opening line; a player target reads the newest stored prop line before as_of.
    """
    is_player = TARGETS[spec.target].entity == "player"
    defs = ENTITY_CATALOGS[TARGETS[spec.target].entity]()
    market = [k for k in spec.features if k in defs and defs[k].uses_market]
    total = int(len(data.rows))
    keep = data.features[market].notna().all(axis=1).to_numpy()
    n_with = int(keep.sum())
    if n_with < (MIN_PLAYER_LINE_ROWS if is_player else MIN_BLENDED_ROWS):
        raise BacktestError(MSG_FEW_PROP_LINES if is_player else MSG_FEW_OPENING)
    rows = data.rows[keep].reset_index(drop=True)
    feats = data.features[keep].reset_index(drop=True)
    cov = {"n_rows_total": total, "n_rows_with_opening": n_with, "share": n_with / total if total else 0.0}
    if is_player:
        player = dict(data.coverage.get("player", {}))
        player.update({"n_rows_total": total, "n_rows_with_prop_line": n_with, "share": cov["share"]})
        return AdapterData(rows=rows, features=feats, coverage={**data.coverage, "player": player})
    return AdapterData(rows=rows, features=feats, coverage={**data.coverage, "opening_line": cov})


def _explain_pipe(pipe, model_type: str, features: list) -> dict:
    """The same output as interpret.explain_model, straight from the fitted pipeline (used when no artifact)."""
    model = pipe.named_steps["model"]
    if model_type == "lightgbm":
        gains = [float(g) for g in model.booster_.feature_importance(importance_type="gain")]
        total = sum(gains)
        values = [g / total for g in gains] if total > 0 else [0.0] * len(gains)
        return {"method": GAIN_METHOD, "items": [{"feature": f, "value": v} for f, v in zip(features, values)]}
    coef = np.asarray(model.coef_, dtype=float).ravel()
    return {"method": LINEAR_METHOD, "intercept": float(np.asarray(model.intercept_, dtype=float).ravel()[0]),
            "items": [{"feature": f, "value": float(c)} for f, c in zip(features, coef)]}


def _final_fit(spec, kind: str, data: AdapterData, min_rows: int, now: datetime) -> dict:
    """Fit on every labeled row whose result is known at run time; explain it and try to freeze it.

    Returns the extra metrics_json keys: interpret, n_final_train and either artifact or artifact_note.
    An oversize envelope or a failed replay drops the artifact with a note; it never fails the run.
    """
    rows, X = data.rows, data.features
    before = (pd.to_datetime(rows["kickoff_utc"], utc=True) < training_bound(pd.Timestamp(now))).to_numpy()
    known = before & (rows["season"].to_numpy() >= FIRST_TRAIN[spec.sport])
    idx = np.flatnonzero(known)
    y = rows["y"].to_numpy(dtype=float)
    if len(idx) < min_rows or (kind == "binary" and len(np.unique(y[idx])) < 2):
        return {"n_final_train": int(len(idx)), "artifact_note": "not frozen: not enough training rows"}
    pipe = build_pipeline(spec.model_type, dict(spec.params), kind)
    pipe.fit(X.iloc[idx], y[idx].astype(int) if kind == "binary" else y[idx])
    features = list(X.columns)
    out: dict = {"n_final_train": int(len(idx))}
    try:
        envelope = serialize.build_artifact(pipe, spec.model_type, kind, features, len(idx), spec.spec_hash)
    except serialize.ArtifactError:
        out["interpret"] = _explain_pipe(pipe, spec.model_type, features)
        out["artifact_note"] = "not frozen: model too large"
        return out
    out["interpret"] = explain_model(envelope)
    try:
        replays = serialize.verify_replay(envelope, pipe, X.iloc[idx[:REPLAY_SAMPLE]])
    except Exception:
        replays = False
    if replays:
        out["artifact"] = envelope
    else:
        out["artifact_note"] = "not frozen: replay check failed"
    return out


def _summarize(spec, kind: str, data: AdapterData, pos, pred, base, folds, *, elapsed: float) -> dict:
    if len(pos) == 0:
        raise BacktestError(MSG_NO_PREDICTIONS)
    g = data.rows.iloc[pos].reset_index(drop=True)
    y = g["y"].to_numpy(dtype=float)
    n_skipped = sum(1 for f in folds if f["status"] == "skipped")
    fold_rows, folds_summarized = _fold_records(folds)
    result: dict = {
        "results_version": RESULTS_VERSION, "model_key": spec.model_key, "variant": spec.variant,
        "spec_hash": spec.spec_hash, "sport": spec.sport, "target": spec.target, "target_kind": kind,
        "model_type": spec.model_type,
        "n_predictions": int(len(pos)), "n_folds": len(folds), "skipped_folds": n_skipped,
        "first_test_season": int(g["season"].min()), "last_test_season": int(g["season"].max()),
        "n_ties_excluded": int(data.coverage.get("n_ties_excluded", 0)),
        "folds": fold_rows, "folds_summarized": folds_summarized,
        "feature_coverage": {k: float(np.isfinite(data.features[k].to_numpy(dtype=float)[pos]).mean())
                             for k in data.features.columns},
        "elapsed_seconds": round(elapsed, 2),
        "note": "closing-line market is a benchmark only, never a feature",
    }
    if "opening_line" in data.coverage:
        result["opening_line_coverage"] = data.coverage["opening_line"]
    if kind == "binary":
        p_mkt, p_elo = g["p_market"].to_numpy(dtype=float), g["p_elo"].to_numpy(dtype=float)
        overall = metrics.summarize_binary(y, pred, p_market=p_mkt, p_elo=p_elo, p_const=base)
        both = np.isfinite(p_mkt)  # same games for the model and every baseline
        common = metrics.summarize_binary(y[both], pred[both], p_market=p_mkt[both], p_elo=p_elo[both],
                                          p_const=base[both]) if both.any() else None
        by_season = {}
        for s in sorted(g["season"].unique()):
            m = (g["season"] == s).to_numpy()
            by_season[str(int(s))] = metrics.summarize_binary(y[m], pred[m], p_market=p_mkt[m], p_elo=p_elo[m],
                                                              p_const=base[m])
        correct = int(y.sum())
        lo, hi = metrics.wilson_interval(correct, len(y))
        result.update(
            skill_vs_market=overall["skill_vs_market"], skill_ci=overall["skill_ci"],
            n_common=overall["n_common"], skill_ci_includes_zero=overall["skill_ci_includes_zero"],
            overall=overall, common=common, by_season=by_season,
            always_home={"accuracy": correct / len(y), "accuracy_ci": [lo, hi], "n": int(len(y))})
        result["calibration"] = interpret_calibration(y, pred)
    else:
        bench = [c for c in g.columns if str(c).startswith("bench_")]
        baselines = {"train_mean": base}
        if bench:   # adapters that name their own benchmarks (player targets): each is a baseline on its rows
            for c in bench:
                baselines[c] = g[c].to_numpy(dtype=float)
            result["bench_coverage"] = {c: {"n": int(np.isfinite(baselines[c]).sum()),
                                            "share": float(np.isfinite(baselines[c]).mean())} for c in bench}
            if "bench_prop_line_closing" in baselines:
                result["lines_share"] = result["bench_coverage"]["bench_prop_line_closing"]["share"]
            if "player" in data.coverage:
                result["player_coverage"] = data.coverage["player"]
        else:
            baselines["market"] = g["market_line"].to_numpy(dtype=float)
        # player rows sharing a game are not independent: their intervals resample whole games (ENG-WR-04)
        groups = g["game_id"].astype(str).to_numpy() if TARGETS[spec.target].entity == "player" else None
        result["metrics"] = metrics.summarize_regression(y, pred, baselines, groups=groups)
        if groups is not None:
            result["ci_method"] = "bootstrap resampling whole games (player-games in one game move together)"
        result["units"] = "points"
        result["note"] = ("errors are in points (mean absolute error, root mean squared error, R2), not Brier "
                          "scores; the stored market line is a benchmark only, never a feature")
    return _clean(result)


# ---------------------------------------------------------------------------
# write phase
# ---------------------------------------------------------------------------

def _num(x) -> Optional[float]:
    return None if x is None or not math.isfinite(float(x)) else float(x)


def _write_predictions(db, run_id: int, kind: str, data: AdapterData, pos, pred, base) -> int:
    g = data.rows.iloc[pos].reset_index(drop=True)
    written = 0
    for s in sorted(g["season"].unique()):
        idx = np.flatnonzero((g["season"] == s).to_numpy())
        rows = []
        for i in idx:
            line = _num(g["market_line"].iloc[i]) if "market_line" in g else None
            rows.append({
                "run_id": run_id, "game_id": str(g["game_id"].iloc[i]), "entity_id": str(g["entity_id"].iloc[i]),
                "season": int(g["season"].iloc[i]), "block": int(g["block"].iloc[i]),
                "kickoff_utc": g["kickoff_utc"].iloc[i].to_pydatetime(), "y": float(g["y"].iloc[i]),
                "y_hat": None if kind == "binary" else float(pred[i]),
                "p": float(pred[i]) if kind == "binary" else None,
                "p_market": _num(g["p_market"].iloc[i]) if "p_market" in g else None,
                "p_elo": _num(g["p_elo"].iloc[i]) if "p_elo" in g else None,
                "p_const": _num(base[i]),
                "extra_json": {"market_line": line} if line is not None else None})
        for start in range(0, len(rows), WRITE_CHUNK):
            written += db.execute(LabRunPrediction.__table__.insert().values(rows[start:start + WRITE_CHUNK])
                                  ).rowcount or 0
        db.commit()  # one short transaction per season
    return written


def _fail(db, rid: int, message: str) -> None:
    db.rollback()
    _close_run(db, rid, "failed", error=message[:200])


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def run_spec_backtest(db, run_id: int, *, min_train_rows: Optional[int] = None, tick: Optional[TickFn] = None,
                      supervised: bool = False) -> int:
    """Run the stored spec of one queued lab_runs row and return its id.

    The run ends done, or failed with a fixed message (known conditions) or GENERIC_ERROR (anything else, detail
    in the server log only). A failure is re-raised after the row is closed, like the default backtests.
    """
    rid, spec_json, stored_hash = _open(db, run_id, supervised)
    started = time.monotonic()
    try:
        try:
            spec = validate_spec(spec_json)
        except SpecError:
            raise BacktestError(MSG_INVALID) from None
        if stored_hash != spec.spec_hash:
            raise BacktestError(MSG_HASH)
        info = TARGETS[spec.target]
        try:
            adapter = get_adapter(spec.sport, info.entity)
        except LookupError:
            raise BacktestError(MSG_NO_ADAPTER) from None
        kind = info.kind
        min_rows = int(adapter.min_train_rows if min_train_rows is None else min_train_rows)

        data = adapter.load(db, spec, int(spec.first_test_season), min_train_rows=min_rows)  # ends its transaction
        db.rollback()  # defensive: nothing may be open until the write phase
        if data.rows is None or len(data.rows) == 0:
            raise BacktestError(MSG_EMPTY)
        if spec.variant == "blended":
            data = _blended_filter(spec, data)  # before the folds: only games with an opening-line value
        first_test = int(data.coverage.get("effective_first_test", spec.first_test_season))
        if int(data.rows["season"].max()) < first_test:
            raise BacktestError(MSG_EMPTY)

        pos, pred, base, folds = _run_folds(spec, kind, data, first_test, min_train_rows=min_rows, tick=tick)
        summary = _summarize(spec, kind, data, pos, pred, base, folds, elapsed=time.monotonic() - started)
        summary.update(_clean(_final_fit(spec, kind, data, min_rows, _utcnow())))
        _write_predictions(db, rid, kind, data, pos, pred, base)
        summary["elapsed_seconds"] = round(time.monotonic() - started, 2)
        _close_run(db, rid, "done", metrics_json=summary)
    except BacktestError as exc:
        _fail(db, rid, str(exc))
        raise
    except Exception:
        db.rollback()
        logger.exception("lab spec backtest run %s failed", rid)
        _close_run(db, rid, "failed", error=GENERIC_ERROR)
        raise
    return rid
