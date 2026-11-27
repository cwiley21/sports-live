"""Resumable backfill of the weekly ridge rating fits (NFLM-03, research P4).

Learner notes
-------------
* The live path reads stored weekly fits and never fits inside the writer. Before it can train a logit on real
  ratings, every (season, week) from 2016 on needs a stored fit. This module creates the missing ones.
* The play and game frames (hundreds of thousands of rows) load once and are handed to every `ensure_fit`
  call. `ensure_fit` commits before its CPU phase and writes in a short transaction, so each week is its own
  commit: an interrupted run keeps every finished week and a rerun skips them (status "cached").
* Weeks come from the games table itself (the same REG and POST weeks `refresh_current_ratings` uses), not a
  hard-coded 1..18 range.
* Logging is season, week and counts only: no URLs, no row data.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from sqlalchemy import select

from src.lab.ratings.ridge_unit import MIN_PLAYS, load_game_frame, load_play_frame
from src.lab.ratings.store import ensure_fit
from src.models import RatingFit

FIRST_SEASON = 2016


def _stored_fits(db) -> dict[tuple[int, int], int]:
    rows = db.execute(select(RatingFit.season, RatingFit.week, RatingFit.id)
                      .where(RatingFit.sport == "nfl", RatingFit.kind == "ridge_epa")).all()
    db.commit()
    return {(int(r.season), int(r.week)): int(r.id) for r in rows}


def backfill_weekly_fits(db, first_season: int = FIRST_SEASON, last_season: Optional[int] = None, *,
                         log: Callable[[str], None] = print, max_seconds: Optional[float] = None,
                         min_plays: int = MIN_PLAYS) -> dict:
    """Fit every missing (season, week) in order. Returns the counts.

    {fitted, cached, skipped_no_plays, failed, remaining, total}. `remaining` is non-zero only when
    `max_seconds` stopped the run between weeks; rerun to continue.
    """
    started = time.monotonic()
    plays = load_play_frame(db)   # each loader ends its own transaction
    games = load_game_frame(db)
    weeks = games.loc[games["week"].notna() & (games["season"] >= first_season), ["season", "week"]]
    if last_season is not None:
        weeks = weeks[weeks["season"] <= last_season]
    targets = sorted({(int(s), int(w)) for s, w in weeks.itertuples(index=False)})
    counts = {"fitted": 0, "cached": 0, "skipped_no_plays": 0, "failed": 0, "remaining": 0,
              "total": len(targets)}
    before = _stored_fits(db)
    for i, (season, week) in enumerate(targets):
        if max_seconds is not None and time.monotonic() - started >= max_seconds:
            counts["remaining"] = len(targets) - i
            log(f"backfill: time budget reached, {counts['remaining']} weeks remaining")
            break
        try:
            fit_id = ensure_fit(db, season, week, plays=plays, games=games, min_plays=min_plays)
        except Exception as exc:
            db.rollback()
            counts["failed"] += 1
            log(f"backfill {season} week {week}: failed ({type(exc).__name__})")
            continue
        if fit_id is None:
            status = "skipped_no_plays"
        elif before.get((season, week)) == fit_id:
            status = "cached"
        else:
            status = "fitted"
        counts[status] += 1
        log(f"backfill {season} week {week}: {status} ({i + 1}/{len(targets)})")
    db.commit()
    return counts
