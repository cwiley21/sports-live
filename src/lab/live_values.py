"""Live predictions and grades for non-probability targets: margin, total and player stat (plan 15.1-24, R-12).

Learner notes
-------------
* A frozen analyst model whose target is a number (home margin, total points, a player's stat) is scored here, in
  its own insert-only tables (`live_value_predictions`, `live_value_grades`). A database trigger refuses UPDATE and
  DELETE, so the record cannot be quietly improved. The binary writers in `src/lab/live.py` and
  `src/lab/nba/live.py` ignore these versions and these writers ignore win-probability versions.
* The artifact is replayed, never refit (A-10): the stored numbers go through `serialize.predict_artifact` on
  features built at as_of = tip-off - 60 minutes. The artifact, the spec hash and the sport are verified every tick;
  a tampered or mismatched version writes nothing.
* The comparison line. A game target compares with the market margin or total (the newer of game_odds and
  game_odds_history, fetched at or before the write). A player target compares with the newest prop line captured
  strictly before as_of and outside the closing window (`prop_lines.line_asof`); the closing line is for grading
  comparisons only and is never stored as the comparison line at write time.
* A player is predicted ONLY when a prop line exists for that game and stat. The market's own list of players it
  expects to play is the only list we have before tip-off, so a player without a line is not predicted. A player who
  then did not play has no actual value: the prediction stays ungraded and is counted `skipped_dnp`.
* Writer timing is the binary writers' (decision 1 = B): a game is looked at while `0 < tip - now <= 60 minutes`; it
  is READY when its line was fetched at or after tip - 90 minutes, or at the hard cutoff `tip - now <= 20 minutes`,
  when a game row is written with whatever exists (the line may be NULL). Nothing is written at or after tip-off.
* Errors are in the target's own units (points, or the stat's units). They are evidence, not a probability score:
  no Brier or log-loss figure is ever computed for these targets.

Session rule (X-1): read and decide, end the transaction, build features with no transaction open, replay the
artifacts with NO transaction open, then insert in one short transaction. `run_live_value_writer` opens its own
Session inside the worker thread and closes it there.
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

from src.lab import metrics, predict, serialize
from src.lab.adapters import get_adapter
from src.lab.live import (BUILDER_PREFIX, CUTOFF_MINUTES, GATE_SMALL_SAMPLE, MIN_N_FOR_INTERVAL, ODDS_FRESH_MINUTES,
                          STARTED_LOOKBACK, _aware, _finite, builder_spec)
from src.lab.pregame.build import LEAD_MINUTES
from src.lab.players.catalog import STAT_COLUMNS
from src.lab.spec import TARGETS
from src.models import LiveValueGrade, LiveValuePrediction

# the adapters register themselves on import
import src.lab.nba.adapter  # noqa: F401,E402
import src.lab.players.adapter  # noqa: F401,E402
import src.lab.pregame.nfl_adapter  # noqa: F401,E402

logger = logging.getLogger(__name__)

SPORTS = ("nfl", "nba")
TYPED_TARGETS = ("home_margin", "total_points", "player_stat")

_COUNT_KEYS = ("due", "written", "written_at_cutoff", "deferred_waiting_line", "skipped_started",
               "skipped_spec_mismatch", "skipped_no_artifact", "skipped_no_features")
_GRADE_KEYS = ("candidates", "graded", "skipped_dnp")

_VERSIONS_SQL = text("SELECT id, model_key, spec_hash, sport, spec_json FROM model_versions WHERE sport = :sport "
                     "ORDER BY id")
_EXISTING_SQL = text("SELECT game_id, entity_id FROM live_value_predictions WHERE model_version_id = :v")
_ARTIFACTS_SQL = text("SELECT id, artifact_json FROM model_versions WHERE id IN :ids"
                      ).bindparams(bindparam("ids", expanding=True))


def _merge(parts: list, keys) -> dict:
    out = {k: 0 for k in keys}
    for p in parts:
        for k in keys:
            out[k] += int(p.get(k, 0))
    return out


# ---------------------------------------------------------------------------
# writer
# ---------------------------------------------------------------------------

def write_live_value_predictions(db, now: datetime, *, sport: str, lead_minutes: int = LEAD_MINUTES,
                                 odds_fresh_minutes: int = ODDS_FRESH_MINUTES,
                                 cutoff_minutes: int = CUTOFF_MINUTES,
                                 elapsed_clock: Callable[[], float] = monotonic) -> dict:
    """Write one insert-only typed prediction per (frozen version, game, entity) that is due. Returns counts.

    Counts are per (version, game, entity): due, written, written_at_cutoff, deferred_waiting_line,
    skipped_started, skipped_spec_mismatch (spec, hash, sport or artifact no longer verifies),
    skipped_no_artifact and skipped_no_features (no rating fit or no history for a due row).
    """
    if sport not in SPORTS:
        raise ValueError("unknown sport")
    if not 0 < lead_minutes <= LEAD_MINUTES:
        raise ValueError(f"lead_minutes must be in (0, {LEAD_MINUTES}]: as_of is tip-off - {LEAD_MINUTES} minutes")
    now = _aware(now)
    started_at = elapsed_clock()
    counts = {k: 0 for k in _COUNT_KEYS}
    fresh_gap = timedelta(minutes=odds_fresh_minutes)
    cutoff_gap = timedelta(minutes=cutoff_minutes)

    def ready_fn(kickoff: datetime, fetched) -> bool:
        kickoff = _aware(kickoff)
        fresh = fetched is not None and _aware(fetched) >= kickoff - fresh_gap
        return fresh or (kickoff - now) <= cutoff_gap

    # ---- 1. read and decide (the adapters read, build features and end their own transactions) -------------------
    usable = []
    for v in db.execute(_VERSIONS_SQL, {"sport": sport}).fetchall():
        if not v.model_key.startswith(BUILDER_PREFIX):
            continue
        spec, status = builder_spec(v)
        if spec is None:
            counts["skipped_spec_mismatch"] += 1
            logger.warning("live value writer: version %s no longer matches its stored spec; skipped", v.id)
            continue
        if spec.target not in TYPED_TARGETS or spec.sport != sport:
            continue   # the binary writers own home_win; a version of another sport is never touched here
        usable.append((int(v.id), spec, v.spec_hash))
    batches = []   # (version id, spec, spec hash, batch)
    for vid, spec, spec_hash in usable:
        existing = {(str(r.game_id), str(r.entity_id)) for r in db.execute(_EXISTING_SQL, {"v": vid}).fetchall()}
        db.rollback()
        adapter = get_adapter(sport, TARGETS[spec.target].entity)
        batch = adapter.live_rows(db, spec, now, lead_minutes, skip=frozenset(existing), ready_fn=ready_fn,
                                  lookback=STARTED_LOOKBACK)
        db.rollback()
        started = batch.rows["kickoff_utc"] <= pd.Timestamp(now) if len(batch.rows) else pd.Series([], dtype=bool)
        counts["skipped_started"] += int(started.sum())
        window = ~started if len(batch.rows) else started
        n_window = int(window.sum())
        n_ready = int((batch.rows["ready"] & window).sum()) if n_window else 0
        counts["due"] += n_window
        counts["skipped_no_features"] += int(batch.dropped)
        counts["deferred_waiting_line"] += n_window - n_ready - int(batch.dropped)
        if n_ready:
            batches.append((vid, spec, spec_hash, batch))

    artifacts: dict = {}
    if batches:
        ids = [b[0] for b in batches]
        stored = {int(r.id): r.artifact_json for r in db.execute(_ARTIFACTS_SQL, {"ids": ids}).fetchall()}
        db.rollback()
        for vid, spec, spec_hash, batch in batches:
            n = int(batch.rows["ready"].sum())
            blob = stored.get(vid)
            if blob is None:
                counts["skipped_no_artifact"] += n
                continue
            model = spec.to_model_def()
            try:
                env = serialize.verify_artifact(blob)
                if (env["spec_hash"] != spec_hash or env["target_kind"] != "continuous"
                        or env["model_type"] != model.recipe.get("model_type")
                        or sorted(env["features"]) != sorted(model.feature_keys)):
                    raise serialize.ArtifactError()
            except serialize.ArtifactError:
                counts["skipped_spec_mismatch"] += n
                logger.warning("live value writer: version %s failed artifact verification; skipped", vid)
                continue
            artifacts[vid] = env
    db.rollback()   # X-1: nothing below reads the database until the short write transaction

    # ---- 2. compute with NO open transaction -----------------------------------------------------------------------
    rows_out: list[dict] = []
    kickoffs: dict = {}
    cutoff_pairs: set = set()
    for vid, spec, _hash, batch in batches:
        env = artifacts.get(vid)
        if env is None:
            continue
        mask = batch.rows["ready"].to_numpy(dtype=bool)
        rows = batch.rows[mask].reset_index(drop=True)
        feats = batch.features[mask].reset_index(drop=True)
        pred = serialize.predict_artifact(env, feats[list(env["features"])].astype(float))
        for i, r in rows.iterrows():
            p = float(pred[i])
            if not math.isfinite(p):
                counts["skipped_spec_mismatch"] += 1
                continue
            kickoff = _aware(r["kickoff_utc"].to_pydatetime())
            as_of = kickoff - timedelta(minutes=LEAD_MINUTES)
            fetched = None if pd.isna(r["line_fetched_at"]) else _aware(r["line_fetched_at"].to_pydatetime())
            values = {k: _finite(feats.at[i, k]) for k in spec.features}
            rows_out.append({
                "model_version_id": vid, "game_id": str(r["game_id"]), "entity_id": str(r["entity_id"]),
                "pred_value": p, "line_value": _finite(r["line_value"]),
                "line_source": None if r["line_source"] is None or pd.isna(r["line_source"]) else str(r["line_source"]),
                "line_fetched_at": fetched,
                "features_json": predict.json_safe({"as_of": as_of.isoformat(), "lead_minutes": LEAD_MINUTES,
                                                    "values": values}),
            })
            key = (vid, str(r["game_id"]), str(r["entity_id"]))
            kickoffs[key] = kickoff
            if fetched is None or fetched < kickoff - fresh_gap:
                cutoff_pairs.add(key)

    # ---- 3. short write transaction ----------------------------------------------------------------------------
    write_time = now + timedelta(seconds=elapsed_clock() - started_at)
    eligible = []
    for row in rows_out:
        if write_time >= kickoffs[(row["model_version_id"], row["game_id"], row["entity_id"])]:
            counts["skipped_started"] += 1
            continue
        eligible.append({**row, "created_at": write_time})
    if eligible:
        table = LiveValuePrediction.__table__
        stmt = (pg_insert(table).values(eligible)
                .on_conflict_do_nothing(index_elements=["model_version_id", "game_id", "entity_id"])
                .returning(table.c.model_version_id, table.c.game_id, table.c.entity_id))
        inserted = {(int(r.model_version_id), r.game_id, r.entity_id) for r in db.execute(stmt).fetchall()}
        db.commit()
        counts["written"] = len(inserted)
        counts["written_at_cutoff"] = len(inserted & cutoff_pairs)
    return counts


async def run_live_value_writer(session_factory: Callable[[], Any], now: datetime) -> dict:
    """The scheduled job: NFL then NBA, each in a worker thread with its own Session (opened and closed there).

    `now` is the job's start. Each pass gets a fresh clock reading taken inside its worker thread (SRV-CR-02):
    `now` plus the time elapsed since the job started, so the NBA pass counts the whole NFL pass and any wait for
    a free worker thread. Without it the tip-off guard would under-read the real clock and could insert a row
    after tip-off with a `created_at` before it, in an insert-only table.
    """
    job_started = monotonic()
    now = _aware(now)

    def work(sport: str) -> dict:
        pass_now = now + timedelta(seconds=monotonic() - job_started)
        db = session_factory()
        try:
            return write_live_value_predictions(db, pass_now, sport=sport)
        finally:
            db.close()

    parts = [await asyncio.to_thread(work, sport) for sport in SPORTS]
    counts = _merge(parts, _COUNT_KEYS)
    logger.info("lab_value_live_writer counts: %s", counts)  # counts only: no feature values, no lines
    return counts


# ---------------------------------------------------------------------------
# grader
# ---------------------------------------------------------------------------

_GAME_UNGRADED_SQL = {
    "nfl": text(
        "SELECT p.id, p.pred_value, p.line_value, mv.target, g.home_score, g.away_score "
        "FROM live_value_predictions p "
        "JOIN model_versions mv ON mv.id = p.model_version_id AND mv.sport = 'nfl' "
        "AND mv.target IN ('home_margin', 'total_points') "
        "JOIN nflverse_games ng ON ng.game_id = p.game_id "
        "JOIN games g ON g.espn_id = ng.espn AND g.sport = 'nfl' "
        "LEFT JOIN live_value_grades gr ON gr.prediction_id = p.id "
        "WHERE gr.id IS NULL AND g.completed IS TRUE AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL "
        "ORDER BY p.id"),
    "nba": text(
        "SELECT p.id, p.pred_value, p.line_value, mv.target, g.home_score, g.away_score "
        "FROM live_value_predictions p "
        "JOIN model_versions mv ON mv.id = p.model_version_id AND mv.sport = 'nba' "
        "AND mv.target IN ('home_margin', 'total_points') "
        "JOIN games g ON g.espn_id = p.game_id AND g.sport = 'nba' "
        "LEFT JOIN live_value_grades gr ON gr.prediction_id = p.id "
        "WHERE gr.id IS NULL AND g.completed IS TRUE AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL "
        "ORDER BY p.id"),
}


# A player prediction is retried only while its game is this recent (SRV-WR-02). Stats arrive within a day or two;
# after the window a row with no stat (did not play, no player row, never ingested) is treated as ungradeable and is
# no longer read, so the grader's work does not grow with history. Nothing is written for it: the tables stay
# insert-only and the track record only ever counts graded rows.
PLAYER_GRADE_WINDOW_DAYS = 7


def _player_sql(column: str):
    """The ungraded-player query for one stat. `column` comes only from the fixed STAT_COLUMNS dictionary."""
    if column not in STAT_COLUMNS.values() or not column.isidentifier():
        raise ValueError("unknown stat column")
    return text(
        f"SELECT p.id, p.pred_value, p.line_value, pgs.did_not_play AS did_not_play, pgs.min AS minutes, "
        f"pgs.{column} AS actual "
        "FROM live_value_predictions p "
        "JOIN model_versions mv ON mv.id = p.model_version_id AND mv.sport = :sport AND mv.target = 'player_stat' "
        "AND (mv.spec_json ->> 'stat') = :stat "
        "JOIN games g ON g.espn_id = p.game_id AND g.sport = :sport AND g.completed IS TRUE "
        "LEFT JOIN players pl ON pl.espn_id = p.entity_id AND pl.sport = :sport "
        "LEFT JOIN player_game_stats pgs ON pgs.player_id = pl.id AND pgs.game_id = g.id "
        "LEFT JOIN live_value_grades gr ON gr.prediction_id = p.id "
        "WHERE gr.id IS NULL AND g.game_date >= :since ORDER BY p.id")


def _grade_row(prediction_id: int, pred: float, line, actual: float, now: datetime) -> dict:
    err = float(pred) - float(actual)
    line_f = _finite(line)
    return {"prediction_id": int(prediction_id), "actual_value": float(actual), "abs_error": abs(err),
            "sq_error": err * err, "line_abs_error": None if line_f is None else abs(line_f - float(actual)),
            "graded_at": now}


def grade_live_value_predictions(db, now: datetime, *, sport: str) -> dict:
    """Insert one grade for every typed prediction whose game is completed with a result. Returns counts.

    Game targets: margin is home minus away, total is home plus away, from the completed ESPN game. Player
    targets: the stat read from player_game_stats through the fixed stat-column dictionary; a player who did not
    play (did_not_play, no minutes in the NBA, or no stat) is left ungraded and counted `skipped_dnp`; once the game
    is older than PLAYER_GRADE_WINDOW_DAYS such a row is no longer read at all (ungradeable). Insert-only:
    ON CONFLICT DO NOTHING, so a second call grades nothing.
    """
    if sport not in SPORTS:
        raise ValueError("unknown sport")
    now = _aware(now)
    out: list[dict] = []
    candidates = dnp = 0
    games = db.execute(_GAME_UNGRADED_SQL[sport]).fetchall()
    player_rows = []
    since = (now - timedelta(days=PLAYER_GRADE_WINDOW_DAYS)).replace(tzinfo=None)   # games.game_date is naive UTC
    for (s, stat), column in STAT_COLUMNS.items():
        if s != sport:
            continue
        player_rows += [(r, ) for r in db.execute(_player_sql(column),
                                                  {"sport": sport, "stat": stat, "since": since}).fetchall()]
    db.commit()   # end the read transaction before the (small) computation
    for r in games:
        candidates += 1
        actual = (float(r.home_score) - float(r.away_score)) if r.target == "home_margin" \
            else float(r.home_score) + float(r.away_score)
        out.append(_grade_row(r.id, r.pred_value, r.line_value, actual, now))
    for (r,) in player_rows:
        candidates += 1
        value = _finite(r.actual)
        played = value is not None and not bool(r.did_not_play)
        if played and sport == "nba":
            played = _finite(r.minutes) is not None and float(r.minutes) > 0
        if not played:
            dnp += 1
            continue
        out.append(_grade_row(r.id, r.pred_value, r.line_value, value, now))
    graded = 0
    if out:
        table = LiveValueGrade.__table__
        stmt = pg_insert(table).values(out).on_conflict_do_nothing(index_elements=["prediction_id"]) \
            .returning(table.c.prediction_id)
        graded = len(db.execute(stmt).fetchall())
        db.commit()
    return {"candidates": candidates, "graded": graded, "skipped_dnp": dnp}


async def run_live_value_grader(session_factory: Callable[[], Any], now: datetime) -> dict:
    """The scheduled grader: NFL then NBA, each with its own Session opened and closed in a worker thread."""

    def work(sport: str) -> dict:
        db = session_factory()
        try:
            return grade_live_value_predictions(db, now, sport=sport)
        finally:
            db.close()

    parts = [await asyncio.to_thread(work, sport) for sport in SPORTS]
    counts = _merge(parts, _GRADE_KEYS)
    logger.info("lab_value_live_grader counts: %s", counts)
    return counts


# ---------------------------------------------------------------------------
# track record (evidence only)
# ---------------------------------------------------------------------------

_TRACK_SQL = text(
    "SELECT g.abs_error, g.sq_error, g.line_abs_error FROM live_value_grades g "
    "JOIN live_value_predictions p ON p.id = g.prediction_id WHERE p.model_version_id = :v ORDER BY p.id")
EVIDENCE_SENTENCE = ("Errors are in points (or the stat's units); this is evidence, not a probability score.")


def _mae_diff(model_err, line_err) -> float:
    return float(np.mean(model_err) - np.mean(line_err))


def _fmt(x) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def _track_text(t: dict) -> str:
    if t["n"] == 0:
        return "No graded predictions yet; the live record is still being built. " + EVIDENCE_SENTENCE
    parts = [f"{t['n']} graded predictions: mean absolute error {_fmt(t['mae'])}, root mean squared error "
             f"{_fmt(t['rmse'])}."]
    if t["mae_diff"] is not None:
        lo, hi = t["mae_diff_ci"]
        verdict = ("the interval includes zero, so no difference from the line is detectable yet"
                   if lo <= 0.0 <= hi else
                   "the model was closer than the line" if hi < 0 else "the line was closer than the model")
        parts.append(f"Against the line on {t['n_with_line']} lined predictions the model's error differs by "
                     f"{t['mae_diff']:+.2f} (95% interval {lo:+.2f} to {hi:+.2f}): {verdict}.")
    elif t["n_with_line"]:
        parts.append(f"Only {t['n_with_line']} predictions have a stored line; too few to compare with it.")
    else:
        parts.append("No stored line to compare with.")
    parts.append(EVIDENCE_SENTENCE)
    if t["n"] < GATE_SMALL_SAMPLE:
        parts.append("Small sample: treat these figures as noise until the record grows.")
    return " ".join(parts)


def value_track_record(db, model_version_id: int) -> dict:
    """Running live error record of one typed version, evidence only (T-15.1-124).

    n, MAE and RMSE over every graded prediction; on the rows that have a stored line, the line's MAE and the
    difference (model MAE minus line MAE, negative means the model was closer) with a seeded bootstrap interval
    (None below 5 rows). There is no Brier score here: these are not probabilities.
    """
    rows = db.execute(_TRACK_SQL, {"v": int(model_version_id)}).fetchall()
    n = len(rows)
    abs_e = np.array([float(r.abs_error) for r in rows], dtype=float)
    sq_e = np.array([float(r.sq_error) for r in rows], dtype=float)
    line_e = np.array([np.nan if r.line_abs_error is None else float(r.line_abs_error) for r in rows], dtype=float)
    out: dict = {"n": n, "mae": None, "rmse": None, "n_with_line": 0, "mae_line": None, "mae_diff": None,
                 "mae_diff_ci": None}
    if n:
        out["mae"] = float(abs_e.mean())
        out["rmse"] = float(math.sqrt(sq_e.mean()))
        lined = np.isfinite(line_e)
        out["n_with_line"] = int(lined.sum())
        if out["n_with_line"]:
            out["mae_line"] = float(line_e[lined].mean())
            if out["n_with_line"] >= MIN_N_FOR_INTERVAL:
                lo, hi = metrics.bootstrap_ci(_mae_diff, (abs_e[lined], line_e[lined]))
                if not (math.isnan(lo) or math.isnan(hi)):
                    out["mae_diff"] = _mae_diff(abs_e[lined], line_e[lined])
                    out["mae_diff_ci"] = [lo, hi]
    out["text"] = _track_text(out)
    return out
