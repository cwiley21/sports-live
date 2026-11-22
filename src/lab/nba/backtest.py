"""Walk-forward backtest of the NBA game-winner model (plan 15.1-04).

Learner notes
-------------
* Same idea as the NFL backtest (src/lab/backtest.py): for each weekly block of the test period the model
  trains only on completed regular-season games that tipped off strictly before `training_bound(cutoff)` of
  that block, predicts the block, then moves on. Nothing is shuffled. A "week" here is the ISO week of the US
  Eastern date (`block_key` in src/lab/nba/features.py), because the NBA plays daily and has no week number.
* Every prediction is stored next to three baselines: always-home (the home win rate before the block), Elo,
  and the no-vig market probability from the latest stored odds snapshot taken at or before tip-off. NBA odds
  history only exists from when it was collected, so the market is compared on the priced subset ("common")
  and `n_common` says how many games that is. The market is a benchmark, never an input.
* The history length is not known in advance, so the first reported season shrinks to what the stored data
  can support instead of failing (see `_effective_first_test`).

Session rule (X-1): read, then end the transaction, compute with no Session in use, then write in short
transactions. Errors stored in `lab_runs.error` are fixed strings; details go to the server log only.
"""
from __future__ import annotations

import logging
import time
from typing import Optional

import numpy as np
import pandas as pd
from sqlalchemy import select, text

from src.config.settings import settings
from src.lab import backtest as nfl_backtest
from src.lab.backtest import (GENERIC_ERROR, BacktestError, TickFn, _clean, _close_run, _open_run, _summaries,
                              _write_predictions)
from src.lab.baselines.market import no_vig_home
from src.lab.baselines.simple import expanding_home_rate
from src.lab.defaults import ModelDef
from src.lab.nba import REG_SEASON_TYPE, SPORT
from src.lab.nba.features import build_nba_features
from src.lab.walk_forward import walk_forward_folds
from src.models import GameOddsHistory

logger = logging.getLogger(__name__)

DEFAULT_MIN_TRAIN_ROWS = 300
_LABEL_SQL = text(
    "SELECT espn_id, season, game_date, home_team_id, away_team_id, home_score, away_score FROM games "
    "WHERE sport = :sport AND season_type = :season_type AND completed IS TRUE AND game_date IS NOT NULL "
    "AND home_score IS NOT NULL AND away_score IS NOT NULL AND espn_id IS NOT NULL AND season >= :first"
)
_LABEL_COLUMNS = ["game_id", "season", "tip", "home_team", "away_team", "home_score", "away_score"]
_ODDS_CHUNK = 1000


def _effective_first_test(model: ModelDef, requested: Optional[int], season_counts: dict, min_train_rows: int) -> int:
    """max(model floor, requested or the setting, first season with enough earlier-or-own games, plus one).

    The last term lets a short stored history shorten the test window instead of failing: the first test
    season is the season after the first one whose stored games reach `min_train_rows`.
    """
    floor = int(model.first_test_season or 0)
    wanted = int(requested or settings.lab_backtest_first_test_season)
    enough = [s for s in sorted(season_counts) if season_counts[s] >= min_train_rows]
    supported = (enough[0] + 1) if enough else 10 ** 6
    return max(floor, wanted, supported)


def _read_market(db, games: pd.DataFrame) -> np.ndarray:
    """No-vig home probability per game from the latest valid snapshot with fetched_at <= tip-off, else NaN."""
    ids = games["game_id"].tolist()
    tip_naive = {gid: pd.Timestamp(t).tz_convert("UTC").tz_localize(None) for gid, t in
                 zip(ids, games["kickoff_utc"])}
    best: dict[str, tuple] = {}
    for start in range(0, len(ids), _ODDS_CHUNK):
        chunk = ids[start:start + _ODDS_CHUNK]
        rows = db.execute(select(GameOddsHistory.game_id, GameOddsHistory.fetched_at,
                                 GameOddsHistory.home_ml_odds, GameOddsHistory.away_ml_odds)
                          .where(GameOddsHistory.sport == SPORT, GameOddsHistory.game_id.in_(chunk))).all()
        for gid, fetched, home_ml, away_ml in rows:
            if fetched is None or pd.Timestamp(fetched) > tip_naive[gid]:
                continue  # snapshot after tip-off is not a pregame price
            p = no_vig_home(home_ml, away_ml)
            if p is None:
                continue
            if gid not in best or fetched > best[gid][0]:
                best[gid] = (fetched, p)
    return np.array([best[g][1] if g in best else np.nan for g in ids], dtype=float)


def _load(db, model: ModelDef, requested: Optional[int], last_season: Optional[int], min_train_rows: int):
    first_label = int(model.first_train_season or 0)
    rows = db.execute(_LABEL_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE, "first": first_label}).fetchall()
    db.commit()  # X-1
    games = pd.DataFrame([tuple(r) for r in rows], columns=_LABEL_COLUMNS)
    if games.empty:
        raise BacktestError("no completed games in the test period")
    games = games[games["home_score"] != games["away_score"]].copy()
    games["game_id"] = games["game_id"].astype(str)
    games["kickoff_utc"] = pd.to_datetime(games["tip"], utc=True)
    games = games.sort_values(["kickoff_utc", "game_id"], kind="stable").reset_index(drop=True)
    if last_season is not None:
        games = games[games["season"] <= int(last_season)].reset_index(drop=True)
    first_test = _effective_first_test(model, requested, games["season"].value_counts().to_dict(), min_train_rows)
    if games.empty or int(games["season"].max()) < first_test:
        raise BacktestError("no completed games in the test period")

    feats, _ = build_nba_features(db, game_ids=games["game_id"].tolist(), feature_keys=model.feature_keys)  # commits
    feats = feats.reindex(games["game_id"])
    games["week"] = feats["block"].to_numpy(dtype=int)
    features = feats[list(model.feature_keys)].reset_index(drop=True).astype(float)  # never the market
    elo_diff = feats["nba_elo_diff"].to_numpy(dtype=float) if "nba_elo_diff" in feats else np.full(len(games), np.nan)
    p_elo = 1.0 / (1.0 + 10.0 ** (-elo_diff / 400.0))  # nba_elo_diff already includes home court
    p_market = _read_market(db, games)
    db.commit()
    inp = nfl_backtest._Inputs(games=games, features=features, p_elo=p_elo, p_market=p_market,
                               market_margin=np.full(len(games), np.nan), fits={}, alphas=[],
                               first_test=first_test, last_season=int(games["season"].max()))
    return inp


def _run_folds(model: ModelDef, inp, *, min_train_rows: int, tick: Optional[TickFn]):
    g = inp.games
    y_win = (g["home_score"] > g["away_score"]).astype(int).to_numpy()
    y_margin = (g["home_score"] - g["away_score"]).astype(float).to_numpy()
    season = g["season"].to_numpy()
    out = {k: [] for k in ("pos", "p", "margin", "p_const")}
    skipped_folds = skipped_rows = n_folds = 0
    last_fit_info: Optional[dict] = None

    for fold in walk_forward_folds(g, inp.first_test, inp.last_season):
        n_folds += 1
        train_idx = fold.train_idx[season[fold.train_idx] >= (model.first_train_season or 0)]
        info = {"season": fold.season, "week": fold.week, "cutoff": fold.cutoff, "n_train": int(len(train_idx)),
                "train_min_season": int(season[train_idx].min()) if len(train_idx) else None,
                "train_max_kickoff": g["kickoff_utc"].iloc[train_idx].max() if len(train_idx) else None,
                "n_test": int(len(fold.test_idx))}
        if len(train_idx) < min_train_rows or len(np.unique(y_win[train_idx])) < 2:
            skipped_folds += 1
            if tick:
                tick(info)
            continue
        p_const = expanding_home_rate(y_win[train_idx])
        p, fit_json = nfl_backtest._fit_predict_pipeline(model, inp.features, y_win, train_idx, fold.test_idx)
        last_fit_info = {"season": fold.season, "week": fold.week, "n_train": int(len(train_idx)),
                         "features": list(inp.features.columns),
                         "coefficients": [float(c) for c in fit_json["coefficients"]],
                         "intercept": float(fit_json["intercept"])}
        keep = np.isfinite(p)
        skipped_rows += int((~keep).sum())
        out["pos"].extend(fold.test_idx[keep].tolist())
        out["p"].extend(p[keep].tolist())
        out["margin"].extend([float("nan")] * int(keep.sum()))
        out["p_const"].extend([p_const] * int(keep.sum()))
        if tick:
            tick(info)
    return out, y_win, y_margin, {"n_folds": n_folds, "skipped_folds": skipped_folds,
                                  "skipped_rows": skipped_rows, "final_fit": last_fit_info}


def run_nba_backtest(db, model: ModelDef, *, first_test_season: Optional[int] = None,
                     last_season: Optional[int] = None, min_train_rows: Optional[int] = None,
                     run_id: Optional[int] = None, created_by: str = "cli", job_id: Optional[int] = None,
                     tick: Optional[TickFn] = None, supervised: bool = False) -> int:
    """Run one walk-forward NBA backtest and return its lab_runs id (same bookkeeping as the NFL path)."""
    min_rows = DEFAULT_MIN_TRAIN_ROWS if min_train_rows is None else int(min_train_rows)
    rid = _open_run(db, model, run_id, created_by, None if job_id is None else int(job_id), supervised)
    started = time.monotonic()
    try:
        inp = _load(db, model, first_test_season, last_season, min_rows)  # read phase; ends with a commit
        db.rollback()
        out, y_win, y_margin, stats = _run_folds(model, inp, min_train_rows=min_rows, tick=tick)
        summary, *arrays = _summaries(model, inp, out, y_win, y_margin, stats, alpha_note=[],
                                      elapsed=time.monotonic() - started)
        summary.pop("alpha", None)
        summary.pop("n_ties_excluded", None)
        summary["effective_first_test_season"] = int(inp.first_test)
        summary["min_train_rows"] = int(min_rows)
        summary["note"] = ("closing-line market is a benchmark only, never a feature; skill versus the market "
                           "uses only games with a stored pre-tip-off price")
        _write_predictions(db, rid, *arrays)
        summary["elapsed_seconds"] = round(time.monotonic() - started, 2)
        _close_run(db, rid, "done", metrics_json=_clean(summary))
    except BacktestError as exc:
        db.rollback()
        _close_run(db, rid, "failed", error=str(exc)[:200])
        raise
    except Exception:
        db.rollback()
        logger.exception("lab NBA backtest %s run %s failed", model.key, rid)
        _close_run(db, rid, "failed", error=GENERIC_ERROR)
        raise
    return rid
