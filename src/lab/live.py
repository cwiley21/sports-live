"""Live predictions, their grades and the running track record (R-12, R-09, D-14, D-15).

Learner notes
-------------
* A live prediction is a promise made BEFORE the game. The table is insert-only (a database trigger refuses
  UPDATE and DELETE), so a track record cannot be quietly improved afterwards. The grade goes in a second table
  because the prediction row can never be edited.
* Same math as the backtest. Features come from `build_pregame_features` at `as_of = kickoff - 60 minutes` (the
  lead the backtest uses) and the probability comes from `src.lab.predict`, so the live record is a fair preview
  of the backtest. The row is written later than as_of (the writer waits for a fresh price), but a later write
  cannot change any feature value: every feature only sees data from before as_of.
* Brier versus the market AT PREDICTION TIME. The price stored beside each prediction is the one the writer could
  see when it wrote the row (`market_fetched_at` says how old it was), not the closing price.

Writer timing (decision 1 = B)
------------------------------
The writer looks at a game only while `0 < kickoff - now <= 60 minutes`. A game is READY when a price fetched
at or after `kickoff - 90 minutes` (and not after now) exists, or when the hard cutoff `kickoff - now <= 20
minutes` is reached; at the cutoff it writes with whatever exists (the market fields may be NULL). A game that is
not ready is DEFERRED: no row, nothing updated, retried on the next tick. Nothing is ever written at or after
kickoff. The row therefore stays insert-only and the R-12 trigger never has to change.

Session rule (X-1)
------------------
Phase 13.1 kills a connection that sits idle in a transaction for 60 seconds. So `write_live_predictions` reads
and decides, ends that transaction, builds features and fits pipelines with NO transaction open, then inserts the
rows in a short new transaction. `run_live_writer` opens its own Session inside the worker thread and closes it
before returning. No Session crosses a thread or stays open across an await.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from time import monotonic
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import numpy as np
import pandas as pd
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.lab import metrics, predict, serialize
from src.lab.availability import training_bound
from src.lab.baselines.market import no_vig_home
from src.lab.defaults import DEFAULT_MODELS, OPENING_KEY, ModelDef
from src.lab.pregame import nfl
from src.lab.pregame.build import LEAD_MINUTES, build_pregame_features
from src.lab.pregame.catalog import CATALOG
from src.lab.ratings import store
from src.lab.ratings.ridge_unit import ALPHA_SELECTED
from src.lab.spec import SpecError, validate_spec
from src.models import LivePrediction, LivePredictionGrade

logger = logging.getLogger(__name__)

SPORT = "nfl"
ODDS_FRESH_MINUTES = 90          # a price fetched at or after kickoff - 90 minutes counts as fresh
CUTOFF_MINUTES = 20              # hard cutoff: write with whatever exists
STARTED_LOOKBACK = timedelta(hours=6)   # games that kicked off this recently are reported as skipped_started
MIN_TRAIN_ROWS = 100             # same default as the backtest
MAX_MISSING_RATING_SHARE = 0.10  # more training rows than this without stored ratings = imputed history (P2)
COLD_START_MAX_ROWS = 120        # the first weeks of history can lack ratings (a fit needs ~5000 plays): exempt
MIN_N_FOR_INTERVAL = 5           # below this a skill interval would be degenerate, so none is returned
GATE_SMALL_SAMPLE = 50           # the track-record text calls anything below this a small sample

_COUNT_KEYS = ("due", "written", "written_at_cutoff", "deferred_waiting_odds", "skipped_no_fit",
               "skipped_no_open_line", "skipped_started", "skipped_no_train", "skipped_spec_mismatch",
               "skipped_unsupported_target", "skipped_imputed_ratings")
_IMPUTED_RATINGS = object()  # sentinel: the training history lacks stored ratings, so the pipeline must not run

_GAMES_SQL = text(
    "SELECT game_id, season, week, kickoff_utc, home_team, away_team, espn FROM nflverse_games "
    "WHERE kickoff_utc IS NOT NULL AND kickoff_utc > :lo AND kickoff_utc <= :hi "
    "AND season_type IN ('REG', 'POST')")
_EXISTING_SQL = text(
    "SELECT model_version_id, game_id FROM live_predictions WHERE game_id IN :ids"
).bindparams(bindparam("ids", expanding=True))
_FITS_SQL = text("SELECT id, season, week, alpha, cutoff_utc FROM rating_fits WHERE sport = :sport AND kind = :kind")
_HISTORY_OBS_SQL = text(
    "SELECT DISTINCT ON (game_id) game_id, home_ml_odds, away_ml_odds, source, fetched_at "
    "FROM game_odds_history WHERE sport = 'nfl' AND game_id IN :ids AND fetched_at <= :now "
    "AND home_ml_odds IS NOT NULL AND away_ml_odds IS NOT NULL "
    "ORDER BY game_id, fetched_at DESC, id DESC"
).bindparams(bindparam("ids", expanding=True))
_CURRENT_OBS_SQL = text(
    "SELECT game_id, home_ml_odds, away_ml_odds, source, fetched_at FROM game_odds "
    "WHERE sport = 'nfl' AND game_id IN :ids AND fetched_at <= :now "
    "AND home_ml_odds IS NOT NULL AND away_ml_odds IS NOT NULL"
).bindparams(bindparam("ids", expanding=True))
_TRAIN_SQL = text(
    "SELECT game_id, season, week, kickoff_utc, home_score, away_score FROM nflverse_games "
    "WHERE season_type = 'REG' AND home_score IS NOT NULL AND away_score IS NOT NULL "
    "AND kickoff_utc IS NOT NULL AND week IS NOT NULL AND season >= :first")
_BLEND_ROWS_SQL = text(
    "SELECT g.home_won, lp.fit_json FROM live_prediction_grades g "
    "JOIN live_predictions lp ON lp.id = g.prediction_id WHERE lp.model_version_id = :v")


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _naive(value: datetime) -> datetime:
    return _aware(value).replace(tzinfo=None)


def _finite(value: Any) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


@dataclass(frozen=True)
class _Obs:
    """A market observation: the no-vig home probability, its source and when it was fetched (aware UTC)."""
    p: float
    source: Optional[str]
    fetched_at: datetime


BUILDER_PREFIX = "lab_"


def builder_spec(v):
    """(ExperimentSpec or None, status) for a builder version row: the target-agnostic half of `builder_model`.

    status is 'ok' or 'mismatch' (the stored spec no longer validates or its hash, key or sport differ). The
    typed writers of plan 15.1-24 (src/lab/live_values.py) use this directly for continuous targets.
    """
    try:
        spec = validate_spec(v.spec_json)
    except SpecError:
        return None, "mismatch"
    if spec.spec_hash != v.spec_hash or spec.model_key != v.model_key or spec.sport != v.sport:
        return None, "mismatch"
    return spec, "ok"


def builder_model(v):
    """(ModelDef or None, status) for a builder version row (model_key lab_..., spec_json, spec_hash, sport).

    status is 'ok', 'mismatch' (the stored spec no longer validates or its hash, key or sport differ) or
    'unsupported' (the target is not a win probability; the binary writers cannot score it, plan 15.1-24).
    """
    spec, status = builder_spec(v)
    if spec is None:
        return None, status
    if spec.target != "home_win":
        return None, "unsupported"
    return spec.to_model_def(), "ok"


_ARTIFACTS_SQL = text("SELECT id, artifact_json FROM model_versions WHERE id IN :ids"
                      ).bindparams(bindparam("ids", expanding=True))


def load_artifacts(db, builders: dict) -> tuple:
    """Verified artifact envelopes for builder versions that have a due game: ({id: envelope}, {bad ids}).

    `builders` is {version id: (ModelDef, spec_hash)}. Loaded lazily (only versions with due games, T-15.1-106)
    and checked every time (T-15.1-101): checksum, size, format, the spec hash, binary kind and the feature set.
    """
    if not builders:
        return {}, set()
    good: dict = {}
    for r in db.execute(_ARTIFACTS_SQL, {"ids": sorted(builders)}).fetchall():
        model, spec_hash = builders[int(r.id)]
        try:
            env = serialize.verify_artifact(r.artifact_json)
            if (env["spec_hash"] != spec_hash or env["target_kind"] != "binary"
                    or env["model_type"] != model.recipe.get("model_type")
                    or sorted(env["features"]) != sorted(model.feature_keys)):
                raise serialize.ArtifactError()
        except serialize.ArtifactError:
            continue
        good[int(r.id)] = env
    return good, set(builders) - set(good)


def artifact_fit_json(env: dict) -> dict:
    """Provenance stored beside an artifact prediction (the weights are not repeated on every row)."""
    return {"kind": "artifact", "model_type": env["model_type"], "checksum": env["checksum"],
            "spec_hash": env["spec_hash"], "format_version": env["format_version"]}


def artifact_probabilities(env: dict, feats: pd.DataFrame, game_ids: list) -> dict:
    """{game_id: p_home} replayed from the stored artifact on the features built for those games."""
    X = feats.reindex(game_ids)[list(env["features"])].astype(float)
    return dict(zip(game_ids, [float(x) for x in serialize.predict_artifact(env, X)]))


def _needs_fit(model: ModelDef) -> bool:
    return model.kind in ("matchup", "blend") or any(k in nfl.RATING_KEYS for k in model.feature_keys)


# ---------------------------------------------------------------------------
# market observation (the newer of the current row and the newest history row)
# ---------------------------------------------------------------------------

def _market_observations(db, espn_ids: list, now: datetime) -> dict:
    """{espn_id: _Obs} using the newer, by fetched_at, of game_odds and the newest game_odds_history row.

    History is content-hash deduped (an unchanged line writes no new row), while game_odds.fetched_at advances on
    every successful fetch, so the current row is what proves an unchanged line is still fresh. Both columns are
    NAIVE UTC: bind a naive `now` and attach UTC before any comparison with an aware datetime. A price fetched
    after `now` is never used.
    """
    if not espn_ids:
        return {}
    params = {"ids": list(espn_ids), "now": _naive(now)}
    best: dict[str, _Obs] = {}
    for statement in (_HISTORY_OBS_SQL, _CURRENT_OBS_SQL):
        for r in db.execute(statement, params).fetchall():
            p = no_vig_home(r.home_ml_odds, r.away_ml_odds)
            if p is None or r.fetched_at is None:
                continue
            obs = _Obs(p=p, source=r.source, fetched_at=_aware(r.fetched_at))
            if r.game_id not in best or obs.fetched_at > best[r.game_id].fetched_at:
                best[r.game_id] = obs
    return best


# ---------------------------------------------------------------------------
# writer
# ---------------------------------------------------------------------------

def _blend_rows(db, version_id: int) -> list:
    """(y, p_matchup, p_open) of this version's graded rows (stored in fit_json when each row was written)."""
    out = []
    for r in db.execute(_BLEND_ROWS_SQL, {"v": version_id}).fetchall():
        fit = r.fit_json if isinstance(r.fit_json, dict) else json.loads(r.fit_json or "{}")
        pm, po = _finite(fit.get("p_matchup")), _finite(fit.get("p_open"))
        if pm is not None and po is not None:
            out.append((int(r.home_won), pm, po))
    return out


def training_frame(rows) -> pd.DataFrame:
    """The writer's training table from `_TRAIN_SQL` rows: ties dropped, y = home win, sorted by kickoff."""
    train = pd.DataFrame([tuple(r) for r in rows],
                         columns=["game_id", "season", "week", "kickoff_utc", "home_score", "away_score"])
    train = train[train["home_score"] != train["away_score"]].copy()  # a tie has no home win or loss
    train["y"] = (train["home_score"] > train["away_score"]).astype(int)
    train["kickoff_utc"] = pd.to_datetime(train["kickoff_utc"], utc=True)
    return train.sort_values(["kickoff_utc", "game_id"], kind="stable").reset_index(drop=True)


def write_live_predictions(db, now: datetime, *, lead_minutes: int = LEAD_MINUTES,
                           odds_fresh_minutes: int = ODDS_FRESH_MINUTES, cutoff_minutes: int = CUTOFF_MINUTES,
                           min_train_rows: int = MIN_TRAIN_ROWS,
                           elapsed_clock: Callable[[], float] = monotonic) -> dict:
    """Write one insert-only live prediction per (frozen model version, game) that is due. Returns counts.

    Counts are per (version, game) pair: due, written, written_at_cutoff, deferred_waiting_odds,
    skipped_no_fit, skipped_no_open_line, skipped_started, plus skipped_no_train (too little history to fit a
    pipeline), skipped_spec_mismatch (the registry recipe no longer matches the frozen version) and
    skipped_imputed_ratings (more than MAX_MISSING_RATING_SHARE of the training rows have no stored rating
    features, so a fit would train on imputed history; nothing is written for that game).
    """
    if not 0 < lead_minutes <= LEAD_MINUTES:
        raise ValueError(f"lead_minutes must be in (0, {LEAD_MINUTES}]: as_of is kickoff - {LEAD_MINUTES} minutes")
    now = _aware(now)
    started_at = elapsed_clock()
    counts = {k: 0 for k in _COUNT_KEYS}

    # ---- 1. read and decide, then end the transaction (X-1) -------------------------------------------------
    versions = db.execute(text("SELECT id, model_key, spec_hash, sport, spec_json FROM model_versions "
                               "ORDER BY id")).fetchall()
    usable = []
    builders: dict = {}   # builder version id -> (ModelDef, spec_hash); their artifact is loaded later
    for v in versions:
        model = DEFAULT_MODELS.get(v.model_key)
        if model is None and v.model_key.startswith(BUILDER_PREFIX) and v.sport == SPORT:
            model, status = builder_model(v)
            if status == "unsupported":
                counts["skipped_unsupported_target"] += 1
                continue
            if status != "ok":
                counts["skipped_spec_mismatch"] += 1
                logger.warning("live writer: builder version %s no longer matches its stored spec; skipped", v.id)
                continue
            builders[int(v.id)] = (model, v.spec_hash)
            usable.append((int(v.id), model))
            continue
        if model is None:
            continue
        if model.sport != SPORT or v.sport != SPORT:
            continue  # NBA versions belong to src.lab.nba.live.write_nba_live_predictions (ESPN-id identity)
        if v.spec_hash != model.spec_hash:
            counts["skipped_spec_mismatch"] += 1
            logger.warning("live writer: version %s no longer matches the registry recipe for %s; skipped",
                           v.id, v.model_key)
            continue
        usable.append((int(v.id), model))
    games = []
    if usable:
        games = db.execute(_GAMES_SQL, {"lo": now - STARTED_LOOKBACK,
                                        "hi": now + timedelta(minutes=lead_minutes)}).fetchall()
    existing: set = set()
    if games:
        existing = {(int(r.model_version_id), r.game_id)
                    for r in db.execute(_EXISTING_SQL, {"ids": [g.game_id for g in games]}).fetchall()}
    fit_ids: dict = {}
    cutoffs: dict = {}
    if games:
        # A week's fit counts as available only when it is current (same alpha and week cutoff, via the same
        # check `ensure_fit` uses). Rows are insert-only, so a game with a stale fit is skipped and retried on
        # the next tick (the refresh job replaces the fit); it is never written from the stale numbers.
        cutoffs = {key: store.week_cutoff(db, *key)
                   for key in {(int(g.season), int(g.week)) for g in games if g.week is not None}}
        fit_ids = {(int(r.season), int(r.week)): int(r.id)
                   for r in db.execute(_FITS_SQL, {"sport": store.SPORT, "kind": store.KIND}).fetchall()
                   if cutoffs.get((int(r.season), int(r.week))) is not None
                   and store.same_fit_config(r.alpha, r.cutoff_utc, ALPHA_SELECTED,
                                             cutoffs[(int(r.season), int(r.week))])}

    window = [g for g in games if g.kickoff_utc > now]
    started = [g for g in games if g.kickoff_utc <= now]
    for _vid, _model in usable:
        counts["skipped_started"] += sum(1 for g in started if (_vid, g.game_id) not in existing)

    pending = [(vid, model, g) for vid, model in usable for g in window if (vid, g.game_id) not in existing]
    counts["due"] = len(pending)

    # fit check first, then the price rule
    stage = []
    for vid, model, g in pending:
        has_fit = g.week is not None and (int(g.season), int(g.week)) in fit_ids
        if _needs_fit(model) and not has_fit:
            counts["skipped_no_fit"] += 1
            continue
        stage.append((vid, model, g))
    espn_ids = sorted({g.espn for _, _, g in stage if g.espn})
    observations = _market_observations(db, espn_ids, now)

    ready = []  # (version id, model, game, obs, written_at_cutoff)
    for vid, model, g in stage:
        kickoff = _aware(g.kickoff_utc)
        obs = observations.get(g.espn) if g.espn else None
        fresh = obs is not None and obs.fetched_at >= kickoff - timedelta(minutes=odds_fresh_minutes)
        at_cutoff = (kickoff - now) <= timedelta(minutes=cutoff_minutes)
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
            logger.warning("live writer: builder versions %s failed artifact verification; skipped", sorted(bad))
            ready = [r for r in ready if r[0] not in bad]

    if not ready:
        db.commit()
        return counts

    week_keys = sorted({(int(g.season), int(g.week)) for _, m, g, _, _ in ready if g.week is not None})
    fits = {key: store.load_fit(db, fit_ids[key]) for key in week_keys if key in fit_ids}

    pipeline_models = [m for vid, m, _, _, _ in ready if m.kind == "pipeline" and vid not in artifacts]
    train = pd.DataFrame(columns=["game_id", "season", "week", "kickoff_utc", "y"])
    if pipeline_models:
        first = min(int(m.first_train_season or 0) for m in pipeline_models)
        rows = db.execute(_TRAIN_SQL, {"first": first}).fetchall()
        train = training_frame(rows)
    beta_rows = {vid: _blend_rows(db, vid) for vid in {vid for vid, m, _, _, _ in ready if m.kind == "blend"}}
    db.commit()  # X-1: nothing below reads the database until the short write transaction

    # ---- 2. features (the builder reads, then ends its own transaction) -----------------------------------------
    ready_ids = list(dict.fromkeys(g.game_id for _, _, g, _, _ in ready))
    keys = list(dict.fromkeys(k for _, m, _, _, _ in ready for k in m.feature_keys))
    include_market = any(CATALOG[k].uses_market for k in keys)
    train_ids = [] if train.empty else train["game_id"].tolist()
    build_ids = list(dict.fromkeys(ready_ids + train_ids))
    feats, _prov = build_pregame_features(db, game_ids=build_ids, feature_keys=keys, include_market=include_market,
                                          fit_missing=False, lead_minutes=LEAD_MINUTES)
    db.rollback()  # defensive: nothing may stay open during the CPU work below

    # ---- 3. compute with NO open transaction ---------------------------------------------------------------------
    week_targets: dict = {}
    for vid, model, g, _o, _c in ready:
        if model.kind == "pipeline" and vid not in artifacts and g.week is not None:
            week_targets.setdefault((vid, (int(g.season), int(g.week))), []).append(g.game_id)
    rows_out: list[dict] = []
    kickoffs: dict[str, datetime] = {}
    cutoff_pairs: set = set()
    pipeline_cache: dict = {}
    artifact_cache: dict = {}
    beta_cache: dict = {}
    for vid, model, g, obs, via_cutoff in ready:
        kickoff = _aware(g.kickoff_utc)
        as_of = kickoff - timedelta(minutes=LEAD_MINUTES)
        key = (int(g.season), int(g.week)) if g.week is not None else None
        fit = fits.get(key) if key else None
        values = {k: _finite(feats.at[g.game_id, k]) for k in model.feature_keys}
        pred_margin: Optional[float] = None

        if model.kind == "matchup":
            p, pred_margin, ref = predict.predict_matchup(fit, g.home_team, g.away_team)
            if p is None:
                counts["skipped_no_fit"] += 1
                continue
            fit_json = {**ref, "season": key[0], "week": key[1]}
        elif vid in artifacts:  # a frozen builder version: replay the stored artifact, never refit (A-10)
            if vid not in artifact_cache:
                artifact_cache[vid] = artifact_probabilities(
                    artifacts[vid], feats, [r[2].game_id for r in ready if r[0] == vid])
            p = artifact_cache[vid].get(g.game_id)
            if p is None or not math.isfinite(p):
                counts["skipped_spec_mismatch"] += 1
                continue
            fit_json = artifact_fit_json(artifacts[vid])
        elif model.kind == "pipeline":
            cache_key = (vid, key)
            if cache_key not in pipeline_cache:
                pipeline_cache[cache_key] = _fit_pipeline_for_week(
                    model, feats, train, key, cutoffs.get(key), week_targets[cache_key], min_train_rows)
            result = pipeline_cache[cache_key]
            if result is _IMPUTED_RATINGS:
                counts["skipped_imputed_ratings"] += 1
                continue
            if result is None or g.game_id not in result[0]:
                counts["skipped_no_train"] += 1
                continue
            p = result[0][g.game_id]
            fit_json = result[1]
        else:  # blend
            p_open = _finite(feats.at[g.game_id, OPENING_KEY])
            if p_open is None:
                counts["skipped_no_open_line"] += 1
                continue
            p_matchup, _m, ref = predict.predict_matchup(fit, g.home_team, g.away_team)
            if p_matchup is None:
                counts["skipped_no_fit"] += 1
                continue
            if vid not in beta_cache:
                recipe = dict(model.recipe)
                graded = beta_rows.get(vid, [])
                if len(graded) >= int(recipe.get("beta_min_rows", 150)):
                    beta_cache[vid] = (predict.fit_beta(graded), "refit", len(graded))
                else:
                    beta_cache[vid] = (float(recipe.get("beta_prior", 0.25)), "prior", len(graded))
            beta, source, n_beta = beta_cache[vid]
            p = predict.predict_blend(p_matchup, p_open, beta)
            fit_json = {"kind": "blend", "beta": beta, "beta_source": source, "n_beta_rows": n_beta,
                        "p_matchup": p_matchup, "p_open": p_open, "matchup_fit": {**ref, "season": key[0],
                                                                                   "week": key[1]}}
        rows_out.append({
            "model_version_id": vid, "game_id": g.game_id, "p_home": float(p), "pred_margin": pred_margin,
            "market_prob": None if obs is None else obs.p,
            "market_source": None if obs is None else obs.source,
            "market_fetched_at": None if obs is None else obs.fetched_at,
            "features_json": predict.json_safe({"as_of": as_of.isoformat(), "lead_minutes": LEAD_MINUTES,
                                                "values": values}),
            "fit_json": predict.json_safe(fit_json),
        })
        kickoffs[g.game_id] = kickoff
        if via_cutoff:
            cutoff_pairs.add((vid, g.game_id))

    # ---- 4. short write transaction -------------------------------------------------------------------------
    write_time = now + timedelta(seconds=elapsed_clock() - started_at)
    eligible_rows = []
    for row in rows_out:
        if write_time >= kickoffs[row["game_id"]]:
            counts["skipped_started"] += 1
            continue
        eligible_rows.append({**row, "created_at": write_time})
    if eligible_rows:
        table = LivePrediction.__table__
        stmt = (pg_insert(table).values(eligible_rows)
                .on_conflict_do_nothing(constraint="uq_live_prediction_version_game")
                .returning(table.c.model_version_id, table.c.game_id))
        inserted = {(int(r.model_version_id), r.game_id) for r in db.execute(stmt).fetchall()}
        db.commit()
        counts["written"] = len(inserted)
        counts["written_at_cutoff"] = len(inserted & cutoff_pairs)
    return counts


def _fit_pipeline_for_week(model: ModelDef, feats: pd.DataFrame, train: pd.DataFrame, key: tuple,
                           cutoff: Optional[datetime], test_ids: list, min_train_rows: int):
    """Fit one pipeline for a (season, week) and predict every ready game of that week.

    Training rows are completed regular-season games that finished before the week's first prediction:
    kickoff strictly before `training_bound(cutoff)` (the backtest's fold rule), from the model's first training season. Returns ({game_id: p_home}, fit_json) or
    None when there is too little history.
    """
    if cutoff is None:
        return None
    rows = train[(train["kickoff_utc"] < training_bound(pd.Timestamp(_aware(cutoff))))
                 & (train["season"] >= int(model.first_train_season or 0))]
    if len(rows) < min_train_rows or rows["y"].nunique() < 2:
        return None
    ids = rows["game_id"].tolist() + test_ids
    X = feats.reindex(ids)[list(model.feature_keys)].astype(float).reset_index(drop=True)
    rating_cols = [k for k in model.feature_keys if k in nfl.RATING_KEYS]
    if rating_cols:  # computed from the in-memory frame, before the pipeline imputes anything
        gone = X.iloc[:len(rows)][rating_cols].isna().any(axis=1).to_numpy()
        lead = int(np.argmin(gone)) if not gone.all() else 0   # leading rows before the first fit existed
        exempt = lead if lead <= COLD_START_MAX_ROWS else 0    # a longer gap is a missing backfill, not cold start
        missing = float(gone[exempt:].mean())
        if missing > MAX_MISSING_RATING_SHARE:
            logger.warning("live writer: week %s-%s skipped, %.0f%% of training rows lack stored ratings "
                           "(limit %.0f%%)", key[0], key[1], 100 * missing, 100 * MAX_MISSING_RATING_SHARE)
            return _IMPUTED_RATINGS
    y = np.concatenate([rows["y"].to_numpy(), np.zeros(len(test_ids), dtype=int)])
    n_train = len(rows)
    p, fit_json = predict.fit_predict_pipeline(model, X, y, np.arange(n_train),
                                               np.arange(n_train, n_train + len(test_ids)))
    fit_json = {**fit_json, "season": key[0], "week": key[1],
                "train_max_kickoff": rows["kickoff_utc"].max().isoformat()}
    return dict(zip(test_ids, [float(x) for x in p])), fit_json


# Public aliases for the preview (plan 17-06): the same functions and constants the writer uses, no new behaviour.
fit_pipeline_for_week = _fit_pipeline_for_week
IMPUTED_RATINGS = _IMPUTED_RATINGS
TRAIN_SQL = _TRAIN_SQL
FITS_SQL = _FITS_SQL
needs_fit = _needs_fit


async def run_live_writer(session_factory: Callable[[], Any], now: datetime) -> dict:
    """The scheduled job: the whole writer runs in a worker thread with its own Session (opened and closed there)."""

    def work() -> dict:
        db = session_factory()
        try:
            return write_live_predictions(db, now)
        finally:
            db.close()

    counts = await asyncio.to_thread(work)
    logger.info("lab_live_writer counts: %s", counts)  # counts only: no feature values, no prices
    return counts


# ---------------------------------------------------------------------------
# grader
# ---------------------------------------------------------------------------

_UNGRADED_SQL = text(
    "SELECT lp.id, lp.p_home, lp.market_prob, g.home_score, g.away_score "
    "FROM live_predictions lp "
    "JOIN nflverse_games ng ON ng.game_id = lp.game_id "
    "JOIN games g ON g.espn_id = ng.espn AND g.sport = 'nfl' "
    "LEFT JOIN live_prediction_grades gr ON gr.prediction_id = lp.id "
    "WHERE gr.id IS NULL AND g.completed IS TRUE "
    "AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL ORDER BY lp.id")


def grade_live_predictions(db, now: datetime) -> dict:
    """Insert a grade for every live prediction whose ESPN game is completed with scores. Returns counts.

    `live_predictions.game_id` is the nflverse id, so the ESPN result is joined through `nflverse_games.espn`.
    A tie has no home win, so it is counted as skipped_tie and not graded. Insert-only: ON CONFLICT DO NOTHING.
    """
    now = _aware(now)
    rows = db.execute(_UNGRADED_SQL).fetchall()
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


# ---------------------------------------------------------------------------
# track record
# ---------------------------------------------------------------------------

_TRACK_SQL = text(
    "SELECT lp.p_home, lp.market_prob, g.home_won FROM live_prediction_grades g "
    "JOIN live_predictions lp ON lp.id = g.prediction_id WHERE lp.model_version_id = :v ORDER BY lp.id")


def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{100.0 * x:.0f}%"


def _track_text(t: dict) -> str:
    if t["n"] == 0:
        return "No graded games yet; the live record is still being built."
    parts = [f"{t['n']} graded games: {_pct(t['accuracy'])} winners "
             f"(95% interval {_pct(t['accuracy_ci'][0])} to {_pct(t['accuracy_ci'][1])})."]
    if t["brier_skill"] is not None:
        verdict = ("the interval includes zero, so no edge over the market is detectable yet"
                   if t["skill_ci_includes_zero"] else
                   "the model beat the market" if t["ci_lo"] > 0 else "the model did worse than the market")
        parts.append(f"Brier skill vs the market {t['brier_skill']:+.3f} on {t['n_with_market']} priced games "
                     f"(95% interval {t['ci_lo']:+.3f} to {t['ci_hi']:+.3f}): {verdict}.")
    else:
        parts.append("Too few games with a stored market price to compare with the market.")
    if t["n"] < GATE_SMALL_SAMPLE:
        parts.append("Small sample: treat these figures as noise until the record grows.")
    return " ".join(parts)


def track_record(db, model_version_id: int) -> dict:
    """Running live record of one frozen version, every figure with its uncertainty (T-15-51).

    accuracy has a Wilson interval; Brier skill is 1 - Brier_model / Brier_market on the games that have a stored
    market price (the same games for both), with a seeded bootstrap interval from `metrics.bootstrap_ci`.
    """
    rows = db.execute(_TRACK_SQL, {"v": int(model_version_id)}).fetchall()
    n = len(rows)
    y = np.array([float(r.home_won) for r in rows], dtype=float)
    p = np.array([float(r.p_home) for r in rows], dtype=float)
    pm = np.array([np.nan if r.market_prob is None else float(r.market_prob) for r in rows], dtype=float)
    out: dict = {"n": n, "accuracy": None, "accuracy_ci": [None, None], "brier": None, "n_with_market": 0,
                 "brier_model_priced": None, "brier_market": None, "brier_skill": None, "skill_ci": [None, None],
                 "ci_lo": None, "ci_hi": None, "skill_ci_includes_zero": None}
    if n:
        correct = int(((p >= 0.5).astype(float) == y).sum())
        lo, hi = metrics.wilson_interval(correct, n)
        out |= {"accuracy": correct / n, "accuracy_ci": [lo, hi], "brier": metrics.brier(y, p)}
        priced = np.isfinite(pm)
        out["n_with_market"] = int(priced.sum())
        if out["n_with_market"]:
            yc, pc, mc = y[priced], p[priced], pm[priced]
            out["brier_model_priced"] = metrics.brier(yc, pc)
            out["brier_market"] = metrics.brier(yc, mc)
            if out["n_with_market"] >= MIN_N_FOR_INTERVAL:
                skill = metrics.brier_skill(yc, pc, mc)
                if not math.isnan(skill):
                    ci_lo, ci_hi = metrics.bootstrap_ci(metrics.brier_skill, (yc, pc, mc))
                    if not (math.isnan(ci_lo) or math.isnan(ci_hi)):
                        out |= {"brier_skill": skill, "skill_ci": [ci_lo, ci_hi], "ci_lo": ci_lo, "ci_hi": ci_hi,
                                "skill_ci_includes_zero": bool(ci_lo <= 0.0 <= ci_hi)}
    out["text"] = _track_text(out)
    return out
