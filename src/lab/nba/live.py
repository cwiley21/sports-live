"""NBA live predictions and their grades (plan 15.1-07): the same insert-only record the NFL has, for the NBA.

Learner notes
-------------
* Why it matters. The NBA plays almost every day, so a frozen NBA model can collect the 50 graded games a
  record needs in about a week. Each prediction is a promise made before tip-off and stored in an insert-only
  table (a database trigger refuses UPDATE and DELETE), so the record cannot be quietly improved later.
* Identity. `live_predictions.game_id` holds the ESPN game id for NBA rows (the NFL rows hold the nflverse id).
  The two never collide, and each writer only looks at versions of its own sport.
* Same math as the backtest. Features are built by `build_nba_features` at `as_of = tip-off - 60 minutes`
  whatever the write time (every feature only sees data from before as_of), and the pipeline is fit on completed
  regular-season games that tipped off strictly before `training_bound(first tip-off of the week block)`: the
  fit the backtest fold for that block uses. A "week" is the ISO week of the US Eastern date (`block_key`).
* Timing (identical to the NFL writer). A game is looked at only while `0 < tip - now <= 60 minutes`. It is READY
  when a stored price fetched at or after `tip - 90 minutes` (and not after now) exists, or at the hard cutoff
  `tip - now <= 20 minutes`, when it is written with whatever exists (market fields may be NULL). Nothing is
  ever written at or after tip-off.
* Prices. The writer only reads NBA game odds the app already stores (game_odds and game_odds_history). It adds no
  Odds API call, so without a stored price the row is written at the cutoff with a null market.

Session rule (X-1): read and decide, end the transaction, build features and fit with NO transaction open, then
insert in one short transaction. `run_nba_live_writer` opens its own Session inside the worker thread.
"""
from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime, timedelta
from time import monotonic
from typing import Any, Callable

import numpy as np
import pandas as pd
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.lab import metrics, predict
from src.lab.availability import training_bound
from src.lab.baselines.market import no_vig_home
from src.lab.defaults import DEFAULT_MODELS
from src.lab.live import (BUILDER_PREFIX, CUTOFF_MINUTES, ODDS_FRESH_MINUTES, STARTED_LOOKBACK, _aware, _finite,
                          _naive, _Obs, artifact_fit_json, artifact_probabilities, builder_model, load_artifacts)
from src.lab.nba import REG_SEASON_TYPE, SPORT
from src.lab.nba.features import block_key, build_nba_features
from src.lab.pregame.build import LEAD_MINUTES
from src.models import LivePrediction, LivePredictionGrade

logger = logging.getLogger(__name__)

MIN_TRAIN_ROWS = 300  # same default as the NBA backtest

_COUNT_KEYS = ("due", "written", "written_at_cutoff", "deferred_waiting_odds", "skipped_started",
               "skipped_no_train", "skipped_spec_mismatch", "skipped_unsupported_target")

_VERSIONS_SQL = text("SELECT id, model_key, spec_hash, sport, spec_json FROM model_versions WHERE sport = :sport "
                      "ORDER BY id")
_GAMES_SQL = text(
    "SELECT espn_id, season, game_date, home_team_id, away_team_id FROM games "
    "WHERE sport = :sport AND season_type = :season_type AND espn_id IS NOT NULL AND game_date IS NOT NULL "
    "AND game_date > :lo AND game_date <= :hi")
_EXISTING_SQL = text(
    "SELECT model_version_id, game_id FROM live_predictions WHERE game_id IN :ids"
).bindparams(bindparam("ids", expanding=True))
_SCHEDULE_SQL = text(
    "SELECT espn_id, season, game_date FROM games "
    "WHERE sport = :sport AND season_type = :season_type AND espn_id IS NOT NULL AND game_date IS NOT NULL "
    "AND season IN :seasons").bindparams(bindparam("seasons", expanding=True))
_TRAIN_SQL = text(
    "SELECT espn_id, season, game_date, home_score, away_score FROM games "
    "WHERE sport = :sport AND season_type = :season_type AND completed IS TRUE AND espn_id IS NOT NULL "
    "AND game_date IS NOT NULL AND home_score IS NOT NULL AND away_score IS NOT NULL AND season >= :first")
_HISTORY_OBS_SQL = text(
    "SELECT DISTINCT ON (game_id) game_id, home_ml_odds, away_ml_odds, source, fetched_at "
    "FROM game_odds_history WHERE sport = :sport AND game_id IN :ids AND fetched_at <= :now "
    "AND home_ml_odds IS NOT NULL AND away_ml_odds IS NOT NULL "
    "ORDER BY game_id, fetched_at DESC, id DESC"
).bindparams(bindparam("ids", expanding=True))
_CURRENT_OBS_SQL = text(
    "SELECT game_id, home_ml_odds, away_ml_odds, source, fetched_at FROM game_odds "
    "WHERE sport = :sport AND game_id IN :ids AND fetched_at <= :now "
    "AND home_ml_odds IS NOT NULL AND away_ml_odds IS NOT NULL"
).bindparams(bindparam("ids", expanding=True))


def _market_observations(db, espn_ids: list, now: datetime) -> dict:
    """{espn_id: _Obs}: the newer, by fetched_at, of game_odds and the newest game_odds_history row (sport nba).

    Both columns are NAIVE UTC: bind a naive `now`, attach UTC before comparing. A price fetched after `now` is
    never used.
    """
    if not espn_ids:
        return {}
    params = {"sport": SPORT, "ids": list(espn_ids), "now": _naive(now)}
    best: dict = {}
    for statement in (_HISTORY_OBS_SQL, _CURRENT_OBS_SQL):
        for r in db.execute(statement, params).fetchall():
            p = no_vig_home(r.home_ml_odds, r.away_ml_odds)
            if p is None or r.fetched_at is None:
                continue
            obs = _Obs(p=p, source=r.source, fetched_at=_aware(r.fetched_at))
            if r.game_id not in best or obs.fetched_at > best[r.game_id].fetched_at:
                best[r.game_id] = obs
    return best


def training_frame(train_rows) -> pd.DataFrame:
    """The writer's training table from `_TRAIN_SQL` rows: ties dropped, y = home win, sorted by tip-off."""
    train = pd.DataFrame([tuple(r) for r in train_rows],
                         columns=["game_id", "season", "tip", "home_score", "away_score"])
    train = train[train["home_score"] != train["away_score"]].copy()
    train["y"] = (train["home_score"] > train["away_score"]).astype(int)
    train["kickoff_utc"] = pd.to_datetime(train["tip"], utc=True)
    return train.sort_values(["kickoff_utc", "game_id"], kind="stable").reset_index(drop=True)


def write_nba_live_predictions(db, now: datetime, *, lead_minutes: int = LEAD_MINUTES,
                               odds_fresh_minutes: int = ODDS_FRESH_MINUTES, cutoff_minutes: int = CUTOFF_MINUTES,
                               min_train_rows: int = MIN_TRAIN_ROWS,
                               elapsed_clock: Callable[[], float] = monotonic) -> dict:
    """Write one insert-only live prediction per (frozen NBA version, game) that is due. Returns counts.

    Counts are per (version, game) pair: due, written, written_at_cutoff, deferred_waiting_odds, skipped_started,
    skipped_no_train (too little history to fit) and skipped_spec_mismatch (registry recipe changed).
    """
    if not 0 < lead_minutes <= LEAD_MINUTES:
        raise ValueError(f"lead_minutes must be in (0, {LEAD_MINUTES}]: as_of is tip-off - {LEAD_MINUTES} minutes")
    now = _aware(now)
    started_at = elapsed_clock()
    counts = {k: 0 for k in _COUNT_KEYS}

    # ---- 1. read and decide, then end the transaction (X-1) ----------------------------------------------
    usable = []
    builders: dict = {}   # builder version id -> (ModelDef, spec_hash); their artifact is loaded later
    for v in db.execute(_VERSIONS_SQL, {"sport": SPORT}).fetchall():
        model = DEFAULT_MODELS.get(v.model_key)
        if model is None and v.model_key.startswith(BUILDER_PREFIX):
            model, status = builder_model(v)
            if status == "unsupported":
                counts["skipped_unsupported_target"] += 1
                continue
            if status != "ok":
                counts["skipped_spec_mismatch"] += 1
                logger.warning("nba live writer: builder version %s no longer matches its stored spec; skipped", v.id)
                continue
            builders[int(v.id)] = (model, v.spec_hash)
            usable.append((int(v.id), model))
            continue
        if model is None or model.sport != SPORT or model.kind != "pipeline":
            continue  # the NFL writer owns every other sport
        if v.spec_hash != model.spec_hash:
            counts["skipped_spec_mismatch"] += 1
            logger.warning("nba live writer: version %s no longer matches the registry recipe for %s; skipped",
                           v.id, v.model_key)
            continue
        usable.append((int(v.id), model))
    games = []
    if usable:
        games = db.execute(_GAMES_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE,
                                        "lo": _naive(now - STARTED_LOOKBACK),
                                        "hi": _naive(now + timedelta(minutes=lead_minutes))}).fetchall()
    existing: set = set()
    if games:
        existing = {(int(r.model_version_id), r.game_id)
                    for r in db.execute(_EXISTING_SQL, {"ids": [g.espn_id for g in games]}).fetchall()}

    window = [g for g in games if _aware(g.game_date) > now]
    started = [g for g in games if _aware(g.game_date) <= now]
    for vid, _model in usable:
        counts["skipped_started"] += sum(1 for g in started if (vid, g.espn_id) not in existing)
    pending = [(vid, model, g) for vid, model in usable for g in window if (vid, g.espn_id) not in existing]
    counts["due"] = len(pending)

    observations = _market_observations(db, sorted({g.espn_id for _, _, g in pending}), now)
    ready = []  # (version id, model, game, obs, written_at_cutoff)
    for vid, model, g in pending:
        tip = _aware(g.game_date)
        obs = observations.get(g.espn_id)
        fresh = obs is not None and obs.fetched_at >= tip - timedelta(minutes=odds_fresh_minutes)
        at_cutoff = (tip - now) <= timedelta(minutes=cutoff_minutes)
        if fresh or at_cutoff:
            ready.append((vid, model, g, obs, at_cutoff and not fresh))
        else:
            counts["deferred_waiting_odds"] += 1
    artifacts: dict = {}
    due_builders = {vid: builders[vid] for vid in {r[0] for r in ready} if vid in builders}
    if due_builders:
        artifacts, bad = load_artifacts(db, due_builders)
        if bad:
            counts["skipped_spec_mismatch"] += sum(1 for r in ready if r[0] in bad)
            logger.warning("nba live writer: builder versions %s failed artifact verification; skipped", sorted(bad))
            ready = [r for r in ready if r[0] not in bad]
    if not ready:
        db.commit()
        return counts

    fit_ready = [m for vid, m, _, _, _ in ready if vid not in artifacts]
    train_rows = []
    if fit_ready:  # an artifact needs no training rows
        first = min(int(m.first_train_season or 0) for m in fit_ready)
        train_rows = db.execute(_TRAIN_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE,
                                             "first": first}).fetchall()
    seasons = sorted({int(g.season) for _, _, g, _, _ in ready})
    schedule = db.execute(_SCHEDULE_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE, "seasons": seasons}).fetchall()
    db.commit()  # X-1: nothing below reads the database until the short write transaction

    train = training_frame(train_rows)
    # the block's first tip-off over its whole schedule: the backtest fold's cutoff
    block_first: dict = {}
    for r in schedule:
        key = (int(r.season), block_key(r.game_date))
        tip = pd.Timestamp(_aware(r.game_date))
        if key not in block_first or tip < block_first[key]:
            block_first[key] = tip

    # ---- 2. features (the builder reads, then ends its own transaction) -----------------------------------
    keys = list(dict.fromkeys(k for _, m, _, _, _ in ready for k in m.feature_keys))
    build_ids = list(dict.fromkeys([g.espn_id for _, _, g, _, _ in ready] + train["game_id"].tolist()))
    feats, _prov = build_nba_features(db, game_ids=build_ids, feature_keys=keys)
    db.rollback()  # defensive: nothing may stay open during the CPU work below

    # ---- 3. compute with NO open transaction -------------------------------------------------------------
    targets: dict = {}
    for vid, _m, g, _o, _c in ready:
        if vid in artifacts:
            continue
        targets.setdefault((vid, int(g.season), block_key(g.game_date)), []).append(g.espn_id)
    fit_cache: dict = {}
    rows_out: list[dict] = []
    tips: dict = {}
    cutoff_pairs: set = set()
    artifact_cache: dict = {}
    for vid, model, g, obs, via_cutoff in ready:
        tip = _aware(g.game_date)
        as_of = tip - timedelta(minutes=LEAD_MINUTES)
        key = (vid, int(g.season), block_key(g.game_date))
        if vid in artifacts:  # a frozen builder version: replay the stored artifact, never refit (A-10)
            if vid not in artifact_cache:
                artifact_cache[vid] = artifact_probabilities(
                    artifacts[vid], feats, [r[2].espn_id for r in ready if r[0] == vid])
            p = artifact_cache[vid].get(g.espn_id)
            if p is None or not math.isfinite(p):
                counts["skipped_spec_mismatch"] += 1
                continue
            result = ({g.espn_id: p}, artifact_fit_json(artifacts[vid]))
        else:
            if key not in fit_cache:
                fit_cache[key] = _fit_block(model, feats, train, key, block_first.get(key[1:]), targets[key],
                                            min_train_rows)
            result = fit_cache[key]
        if result is None or g.espn_id not in result[0]:
            counts["skipped_no_train"] += 1
            continue
        values = {k: _finite(feats.at[g.espn_id, k]) for k in model.feature_keys}
        rows_out.append({
            "model_version_id": vid, "game_id": g.espn_id, "p_home": float(result[0][g.espn_id]),
            "pred_margin": None,
            "market_prob": None if obs is None else obs.p,
            "market_source": None if obs is None else obs.source,
            "market_fetched_at": None if obs is None else obs.fetched_at,
            "features_json": predict.json_safe({"as_of": as_of.isoformat(), "lead_minutes": LEAD_MINUTES,
                                                "values": values}),
            "fit_json": predict.json_safe(result[1]),
        })
        tips[(vid, g.espn_id)] = tip
        if via_cutoff:
            cutoff_pairs.add((vid, g.espn_id))

    # ---- 4. short write transaction ---------------------------------------------------------------------
    write_time = now + timedelta(seconds=elapsed_clock() - started_at)
    eligible = []
    for row in rows_out:
        if write_time >= tips[(row["model_version_id"], row["game_id"])]:
            counts["skipped_started"] += 1
            continue
        eligible.append({**row, "created_at": write_time})
    if eligible:
        table = LivePrediction.__table__
        stmt = (pg_insert(table).values(eligible)
                .on_conflict_do_nothing(constraint="uq_live_prediction_version_game")
                .returning(table.c.model_version_id, table.c.game_id))
        inserted = {(int(r.model_version_id), r.game_id) for r in db.execute(stmt).fetchall()}
        db.commit()
        counts["written"] = len(inserted)
        counts["written_at_cutoff"] = len(inserted & cutoff_pairs)
    return counts


def _fit_block(model, feats: pd.DataFrame, train: pd.DataFrame, key: tuple, cutoff, test_ids: list,
               min_train_rows: int):
    """Fit one pipeline for a (version, season, block) and predict every ready game of that block.

    Training rows: completed regular-season games from the model's first training season whose tip-off is
    strictly before `training_bound(block's first tip-off)` (the backtest fold rule). None when history is too thin.
    """
    if cutoff is None:
        return None
    rows = train[(train["kickoff_utc"] < training_bound(cutoff))
                 & (train["season"] >= int(model.first_train_season or 0))]
    if len(rows) < min_train_rows or rows["y"].nunique() < 2:
        return None
    ids = rows["game_id"].tolist() + list(test_ids)
    X = feats.reindex(ids)[list(model.feature_keys)].astype(float).reset_index(drop=True)
    y = np.concatenate([rows["y"].to_numpy(), np.zeros(len(test_ids), dtype=int)])
    n_train = len(rows)
    p, fit_json = predict.fit_predict_pipeline(model, X, y, np.arange(n_train),
                                               np.arange(n_train, n_train + len(test_ids)))
    fit_json = {**fit_json, "season": key[1], "block": key[2],
                "train_max_kickoff": rows["kickoff_utc"].max().isoformat()}
    return dict(zip(test_ids, [float(x) for x in p])), fit_json


# Public aliases for the preview (plan 17-06): the same functions and constants the writer uses, no new behaviour.
fit_block = _fit_block
TRAIN_SQL = _TRAIN_SQL
SCHEDULE_SQL = _SCHEDULE_SQL


async def run_nba_live_writer(session_factory: Callable[[], Any], now: datetime) -> dict:
    """The scheduled job: the whole writer runs in a worker thread with its own Session (opened and closed there)."""

    job_started = monotonic()
    now = _aware(now)

    def work() -> dict:
        # SRV-CR-02: count the wait for a free worker thread (long exports hold them) in the tip-off guard's clock
        pass_now = now + timedelta(seconds=monotonic() - job_started)
        db = session_factory()
        try:
            return write_nba_live_predictions(db, pass_now)
        finally:
            db.close()

    counts = await asyncio.to_thread(work)
    logger.info("lab_nba_live_writer counts: %s", counts)  # counts only: no feature values, no prices
    return counts


# ---------------------------------------------------------------------------
# grader
# ---------------------------------------------------------------------------

_UNGRADED_SQL = text(
    "SELECT lp.id, lp.p_home, lp.market_prob, g.home_score, g.away_score "
    "FROM live_predictions lp "
    "JOIN model_versions mv ON mv.id = lp.model_version_id AND mv.sport = :sport "
    "JOIN games g ON g.espn_id = lp.game_id AND g.sport = :sport "
    "LEFT JOIN live_prediction_grades gr ON gr.prediction_id = lp.id "
    "WHERE gr.id IS NULL AND g.completed IS TRUE "
    "AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL ORDER BY lp.id")


def grade_nba_live_predictions(db, now: datetime) -> dict:
    """Insert one grade for every NBA live prediction whose ESPN game is completed with scores. Returns counts.

    Insert-only: ON CONFLICT DO NOTHING, so a second run grades nothing. A tie has no home win (it cannot occur
    in the NBA) and is counted as skipped_tie rather than graded.
    """
    now = _aware(now)
    rows = db.execute(_UNGRADED_SQL, {"sport": SPORT}).fetchall()
    db.commit()  # end the read transaction before the (small) computation
    out, ties = [], 0
    for r in rows:
        if r.home_score == r.away_score:
            ties += 1
            continue
        y = 1.0 if r.home_score > r.away_score else 0.0
        p = float(r.p_home)
        out.append({
            "prediction_id": int(r.id), "home_won": int(y), "brier": (p - y) ** 2,
            "brier_market": None if r.market_prob is None else (float(r.market_prob) - y) ** 2,
            "logloss": metrics.log_loss_clipped([y], [p]), "graded_at": now,
        })
    graded = 0
    if out:
        table = LivePredictionGrade.__table__
        stmt = pg_insert(table).values(out).on_conflict_do_nothing(index_elements=["prediction_id"]) \
            .returning(table.c.prediction_id)
        graded = len(db.execute(stmt).fetchall())
        db.commit()
    return {"candidates": len(rows), "graded": graded, "skipped_tie": ties}
