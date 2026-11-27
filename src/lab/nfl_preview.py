"""Preview probabilities for every game of an NFL week, from a published frozen version (plan 17-06).

Learner notes
-------------
* A preview is the number the live writer WOULD write if it ran now. To make that literally true it calls the
  writer's own functions (`live.fit_pipeline_for_week`, `predict.predict_matchup`, `build_pregame_features`), so
  a preview and the official row agree on identical data (test_preview_equals_official). Nothing is written.
* One fit per (version, season, week): the weekly pipeline fit is shared by all games of the week and cached
  for `PREVIEW_TTL_SECONDS`. Concurrent callers share one computation (single flight), so a busy page costs one
  fit, not one per visitor (T-17-22). The cache is in-process: each web worker holds its own copy.
* Session rule (X-1): the blocking work runs in a worker thread (`preview_week_async` -> `asyncio.to_thread`)
  with its own short Session, and no transaction stays open while features are built or the model is fit.
* A game that cannot be previewed (no stored fit, too little history, imputed ratings) gets None; it never
  breaks the rest of the week.
"""
from __future__ import annotations

import asyncio
import copy
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional

from sqlalchemy import text

from src.lab import live, predict, why
from src.lab.defaults import DEFAULT_MODELS
from src.lab.preview_cache import TtlSingleFlight
from src.lab.pregame.build import LEAD_MINUTES, build_pregame_features
from src.lab.pregame.catalog import CATALOG
from src.lab.ratings import store
from src.lab.ratings.ridge_unit import ALPHA_SELECTED

logger = logging.getLogger(__name__)

PREVIEW_TTL_SECONDS = 300.0   # how long a week's preview is reused
MAX_GAMES_PER_WEEK = 20       # a regular NFL week has at most 16; anything larger is refused (T-17-22)

_CACHE = TtlSingleFlight(PREVIEW_TTL_SECONDS)

_WEEK_GAMES_SQL = text(
    "SELECT game_id, home_team, away_team FROM nflverse_games "
    "WHERE season = :season AND week = :week AND kickoff_utc IS NOT NULL AND season_type IN ('REG', 'POST') "
    "ORDER BY kickoff_utc, game_id")


class PreviewRefused(ValueError):
    """The week has more games than a preview will compute."""


@dataclass(frozen=True)
class _Version:
    """The few plain fields a preview needs (so no ORM object crosses into the worker thread)."""
    id: int
    model_key: str
    spec_hash: Optional[str]
    sport: str


def _version_info(version: Any) -> _Version:
    if isinstance(version, _Version):
        return version
    return _Version(id=int(version.id), model_key=str(version.model_key), spec_hash=version.spec_hash,
                    sport=str(version.sport))


def clear_cache() -> None:
    _CACHE.clear()


def _compute(db, v: _Version, season: int, week: int, min_train_rows: int) -> dict:
    games = db.execute(_WEEK_GAMES_SQL, {"season": season, "week": week}).fetchall()
    if len(games) > MAX_GAMES_PER_WEEK:
        raise PreviewRefused("too many games in one week")
    out: dict = {g.game_id: None for g in games}
    model = DEFAULT_MODELS.get(v.model_key)
    if (not games or model is None or model.sport != live.SPORT or v.sport != live.SPORT
            or v.spec_hash != model.spec_hash or model.kind not in ("matchup", "pipeline")):
        db.rollback()
        return out
    key = (season, week)
    cutoff = store.week_cutoff(db, season, week)

    if model.kind == "matchup":
        fit = None
        if cutoff is not None:
            for r in db.execute(live.FITS_SQL, {"sport": store.SPORT, "kind": store.KIND}).fetchall():
                if (int(r.season), int(r.week)) == key and store.same_fit_config(r.alpha, r.cutoff_utc,
                                                                                  ALPHA_SELECTED, cutoff):
                    fit = store.load_fit(db, int(r.id))
                    break
        db.rollback()
        for g in games:
            try:
                p, _margin, ref = predict.predict_matchup(fit, g.home_team, g.away_team)
                if p is None:
                    continue
                parts = why.matchup_why(ref["contributions"], g.home_team, g.away_team)
                out[g.game_id] = {"p_home": float(p), "why_parts": parts or None}
            except Exception:
                logger.exception("preview: matchup game %s skipped", g.game_id)
        return out

    # pipeline: the writer's training table, features and weekly fit
    train = live.training_frame(db.execute(live.TRAIN_SQL, {"first": int(model.first_train_season or 0)}).fetchall())
    db.rollback()  # the reads are done; the builder opens its own short transaction
    keys = list(model.feature_keys)
    test_ids = [g.game_id for g in games]
    train_ids = [] if train.empty else train["game_id"].tolist()
    feats, _prov = build_pregame_features(db, game_ids=list(dict.fromkeys(test_ids + train_ids)), feature_keys=keys,
                                          include_market=any(CATALOG[k].uses_market for k in keys),
                                          fit_missing=False, lead_minutes=LEAD_MINUTES)
    db.rollback()  # nothing may stay open during the fit below

    result = live.fit_pipeline_for_week(model, feats, train, key, cutoff, test_ids, min_train_rows)
    if result is None or result is live.IMPUTED_RATINGS:
        return out
    probs, fit_json = result
    for g in games:
        try:
            if g.game_id not in probs:
                continue
            values = {k: live._finite(feats.at[g.game_id, k]) for k in keys}
            parts = why.logit_why(fit_json, values, g.home_team, g.away_team)
            out[g.game_id] = {"p_home": float(probs[g.game_id]), "why_parts": parts or None}
        except Exception:
            logger.exception("preview: game %s skipped", g.game_id)
    return out


def preview_week(session_factory: Callable[[], Any], version: Any, season: int, week: int,
                 now: Optional[datetime] = None, *, min_train_rows: int = live.MIN_TRAIN_ROWS) -> dict:
    """{game_id: {"p_home", "why_parts"} or None} for every game of the week; blocking, so use the async wrapper.

    `now` is accepted for call-site symmetry with the writer; the numbers never depend on it (features are built
    as of kickoff - 60 minutes, exactly like the official row). Writes nothing.
    """
    v = _version_info(version)
    season, week = int(season), int(week)

    def compute() -> dict:
        db = session_factory()   # its own short Session, opened and closed here
        try:
            return _compute(db, v, season, week, int(min_train_rows))
        finally:
            db.close()

    return copy.deepcopy(_CACHE.get_or_compute((v.id, season, week, int(min_train_rows)), compute))


async def preview_week_async(session_factory: Callable[[], Any], version: Any, season: int, week: int,
                             now: Optional[datetime] = None, *, min_train_rows: int = live.MIN_TRAIN_ROWS) -> dict:
    """`preview_week` in a worker thread, so the event loop and the scheduler lease are never blocked."""
    v = _version_info(version)   # read the ORM fields here, on the caller's thread
    return await asyncio.to_thread(preview_week, session_factory, v, season, week, now,
                                   min_train_rows=min_train_rows)
