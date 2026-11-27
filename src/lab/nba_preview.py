"""Preview probability for a not-yet-official NBA game, from a published frozen version (plan 17-06).

Learner notes
-------------
* Same idea as `nfl_preview`: the number the NBA live writer WOULD write, computed with the writer's own
  functions (`build_nba_features`, `nba.live.fit_block`), so preview and official row agree on identical data.
* One fit per (version, season, ISO block): the fit does not depend on which game of the block asks, so the whole
  block is predicted once and cached with the shared TTL / single-flight helper. Writes nothing.
* The blocking work runs in a worker thread with its own short Session (`preview_nba_game_async`), and no
  transaction stays open while features are built or the model is fit (X-1).
* None (never an exception) when the game is unknown, not a regular-season game, or history is too short.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any, Callable, Optional

import pandas as pd
from sqlalchemy import text

from src.lab.defaults import DEFAULT_MODELS
from src.lab.live import _aware
from src.lab.nba import REG_SEASON_TYPE, SPORT
from src.lab.nba import live as nba_live
from src.lab.nba.features import block_key, build_nba_features
from src.lab.nfl_preview import _Version, _version_info
from src.lab.preview_cache import TtlSingleFlight

logger = logging.getLogger(__name__)

PREVIEW_TTL_SECONDS = 300.0
MAX_GAMES_PER_BLOCK = 120   # an NBA ISO week has well under 100 games; anything larger is refused (T-17-22)

_CACHE = TtlSingleFlight(PREVIEW_TTL_SECONDS)

_GAME_SQL = text("SELECT season, game_date FROM games WHERE sport = :sport AND season_type = :season_type "
                 "AND espn_id = :espn AND game_date IS NOT NULL")


def clear_cache() -> None:
    _CACHE.clear()


def _compute_block(db, v: _Version, season: int, block: int, min_train_rows: int) -> dict:
    """{espn_id: p_home} for every regular-season game of the (season, block); empty when it cannot be fitted."""
    model = DEFAULT_MODELS.get(v.model_key)
    if model is None or model.sport != SPORT or v.sport != SPORT or v.spec_hash != model.spec_hash \
            or model.kind != "pipeline":
        db.rollback()
        return {}
    schedule = db.execute(nba_live.SCHEDULE_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE,
                                                  "seasons": [season]}).fetchall()
    block_games = [r for r in schedule if block_key(r.game_date) == block]
    if len(block_games) > MAX_GAMES_PER_BLOCK:
        db.rollback()
        raise ValueError("too many games in one block")
    if not block_games:
        db.rollback()
        return {}
    cutoff = min(pd.Timestamp(_aware(r.game_date)) for r in block_games)
    train_rows = db.execute(nba_live.TRAIN_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE,
                                                 "first": int(model.first_train_season or 0)}).fetchall()
    db.rollback()   # the reads are done; the builder opens its own short transaction
    train = nba_live.training_frame(train_rows)
    test_ids = [r.espn_id for r in block_games]
    keys = list(model.feature_keys)
    feats, _prov = build_nba_features(db, game_ids=list(dict.fromkeys(test_ids + train["game_id"].tolist())),
                                      feature_keys=keys)
    db.rollback()   # nothing may stay open during the fit below
    result = nba_live.fit_block(model, feats, train, (v.id, season, block), cutoff, test_ids, min_train_rows)
    if result is None:
        return {}
    return {gid: float(p) for gid, p in result[0].items()}


def preview_nba_game(session_factory: Callable[[], Any], version: Any, espn_game_id: str,
                     now: Optional[datetime] = None, *, min_train_rows: int = nba_live.MIN_TRAIN_ROWS
                     ) -> Optional[dict]:
    """{"p_home": float} for one NBA game, or None when it cannot be previewed. Blocking; writes nothing.

    `now` is accepted for call-site symmetry with the writer; the number never depends on it (features are
    built as of tip-off - 60 minutes, exactly like the official row).
    """
    v = _version_info(version)
    espn = str(espn_game_id)
    db = session_factory()   # its own short Session, opened and closed here
    try:
        row = db.execute(_GAME_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE, "espn": espn}).fetchone()
        db.rollback()
        if row is None:
            return None
        season, block = int(row.season), block_key(row.game_date)

        def compute() -> dict:
            return _compute_block(db, v, season, block, int(min_train_rows))

        try:
            probs = _CACHE.get_or_compute((v.id, season, block, int(min_train_rows)), compute)
        except Exception:
            logger.exception("nba preview: block %s-%s failed", season, block)
            return None
    finally:
        db.close()
    p = probs.get(espn)
    return None if p is None else {"p_home": float(p)}


async def preview_nba_game_async(session_factory: Callable[[], Any], version: Any, espn_game_id: str,
                                 now: Optional[datetime] = None, *,
                                 min_train_rows: int = nba_live.MIN_TRAIN_ROWS) -> Optional[dict]:
    """`preview_nba_game` in a worker thread, so the event loop and the scheduler lease are never blocked."""
    v = _version_info(version)   # read the ORM fields here, on the caller's thread
    return await asyncio.to_thread(preview_nba_game, session_factory, v, espn_game_id, now,
                                   min_train_rows=min_train_rows)
