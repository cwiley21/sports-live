"""Stored weekly rating fits: one per (season, week), refreshed by a leader-gated job.

Learner note (SQL). `rating_fits` has one row per fit, `rating_values` has one row per (fit, team, unit)
and is removed with its fit (ON DELETE CASCADE). The outlook page only READS these rows; the heavy
fit never runs inside a web request.

The "ON CONFLICT DO NOTHING" insert is the guard against two workers fitting the same week at once:
the table has a unique key on (sport, kind, season, week), the first writer wins and the second gets
no row back, so it just reads the winner's id. Because fits are expensive and the job runs on a timer,
`ensure_fit` also does nothing when a stored fit already covers every completed game before the cutoff.

Session rule (X-1). Phase 13.1 kills a connection idle in a transaction for 60 seconds. Every function
here that fits does it in this order: (1) a short read transaction (cutoff, game count, existing fit,
frames), (2) `commit()` so no transaction is open, (3) the CPU-heavy fit, (4) a new short transaction
for the writes. Sessions are never shared across threads.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import pandas as pd
from sqlalchemy import delete, func, insert, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.lab.availability import training_bound
from src.lab.ratings.ridge_unit import (
    ALPHA_SELECTED, MIN_PLAYS, PLAY_FILTER_SQL, UNITS, RatingFitResult, fit_ratings_from_frame,
    load_game_frame, load_play_frame,
)
from src.lab.ratings.points_total import fit_points_model
from src.lab.ratings.tune import RECORDED_GRID_MSE
from src.models import NflverseGame, RatingFit, RatingValue

logger = logging.getLogger(__name__)

SPORT = "nfl"
KIND = "ridge_epa"
UPCOMING_DAYS = 8  # a week is refreshed when one of its games kicks off within this many days

_SEASON_TYPES = ("REG", "POST")


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def week_cutoff(db, season: int, week: int) -> Optional[datetime]:
    """Earliest kickoff among that week's games (tz-aware UTC); the as-of cutoff for the week's fit.

    Falls back to midnight UTC of the earliest gameday when no kickoff time is stored.
    """
    row = db.execute(
        select(func.min(NflverseGame.kickoff_utc), func.min(NflverseGame.gameday)).where(
            NflverseGame.season == season, NflverseGame.week == week,
            NflverseGame.season_type.in_(_SEASON_TYPES))
    ).one()
    if row[0] is not None:
        return _utc(row[0])
    if row[1] is not None:
        return _utc(row[1])
    return None


def _count_available_games(db, cutoff: datetime) -> int:
    """Games before the cutoff's training bound that have at least one usable play (the fit's own rule)."""
    cutoff_u = training_bound(_utc(cutoff))
    sql = text(
        f"""
        SELECT COUNT(DISTINCT p.game_id)
          FROM nflverse_plays p
          JOIN nflverse_games g ON g.game_id = p.game_id
         WHERE {PLAY_FILTER_SQL}
           AND ((g.kickoff_utc IS NOT NULL AND g.kickoff_utc < :cutoff)
             OR (g.kickoff_utc IS NULL AND g.gameday < :cutoff_day))
        """
    )
    day = cutoff_u.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    return int(db.execute(sql, {"cutoff": cutoff_u, "cutoff_day": day}).scalar() or 0)


def _params_json(fit: RatingFitResult, alpha_grid_mse: Optional[dict],
                 total_points: Optional[dict] = None) -> dict:
    params = {
        "version": 1,
        "alpha": fit.alpha,
        "intercept": dict(fit.intercept),
        "home": dict(fit.home),
        "a": fit.a, "b": fit.b, "resid_sd": fit.resid_sd,
        "win_coef": fit.win_coef, "win_intercept": fit.win_intercept,
        "n_pass_pg": fit.n_pass_pg, "n_rush_pg": fit.n_rush_pg,
        "n_train_games": fit.n_train_games,
        # the key is always present once a fit is stored by this code; None means too few games for a total
        "total_points": total_points,
    }
    grid = alpha_grid_mse if alpha_grid_mse is not None else fit.alpha_grid_mse
    if grid is not None:
        params["alpha_grid_mse"] = grid
    return params


def same_fit_config(row_alpha: Optional[float], row_cutoff: Optional[datetime], alpha: float,
                    cutoff: datetime) -> bool:
    """True when a stored fit was built with this alpha and this week cutoff (a game count alone cannot tell)."""
    if row_alpha is None or row_cutoff is None:
        return False
    return abs(float(row_alpha) - float(alpha)) <= 1e-9 and _utc(row_cutoff) == _utc(cutoff)


def _fit_key(season: int, week: int):
    return (RatingFit.sport == SPORT, RatingFit.kind == KIND,
            RatingFit.season == season, RatingFit.week == week)


def _ensure(
    db, season: int, week: int, *, alpha: float, plays: Optional[pd.DataFrame],
    games: Optional[pd.DataFrame], replace_if_stale: bool, min_plays: int,
    alpha_grid_mse: Optional[dict],
) -> tuple[Optional[int], str]:
    """Returns (fit id or None, status) with status in cached | fitted | unavailable."""
    if alpha_grid_mse is None and RECORDED_GRID_MSE and alpha == ALPHA_SELECTED:
        alpha_grid_mse = dict(RECORDED_GRID_MSE)  # provenance: how the stored alpha was chosen
    # 1. read phase (short transaction)
    cutoff = week_cutoff(db, season, week)
    if cutoff is None:
        db.commit()
        return None, "unavailable"
    available = _count_available_games(db, cutoff)
    existing = db.execute(select(RatingFit.id, RatingFit.n_games, RatingFit.alpha, RatingFit.cutoff_utc,
                                 RatingFit.params_json)
                          .where(*_fit_key(season, week))).first()
    # a fit stored before the points model existed has no total_points key: refit it on the next refresh
    has_total = existing is not None and "total_points" in (existing.params_json or {})
    # A fit is current only when it has the requested alpha and the schedule's cutoff AND covers every game
    # available before that cutoff. A game count alone kept fits built with an older alpha (WR-01).
    config_current = existing is not None and same_fit_config(existing.alpha, existing.cutoff_utc, alpha, cutoff)
    up_to_date = config_current and has_total and (existing.n_games or 0) >= available if existing else False
    if existing is not None and (not replace_if_stale or up_to_date):
        db.commit()
        return existing.id, "cached"
    if available == 0:
        db.commit()
        return None, "unavailable"
    if plays is None:
        plays = load_play_frame(db)  # ends its own transaction
    if games is None:
        games = load_game_frame(db)
    db.commit()  # 2. no transaction is open from here until the write phase (X-1)

    # 3. CPU phase
    result = fit_ratings_from_frame(plays, games, cutoff, alpha, min_plays=min_plays)
    if result is None:
        return None, "unavailable"
    total_points = fit_points_model(games, cutoff)  # still no transaction open (X-1)

    # 4. write phase (short transaction)
    try:
        if existing is not None:
            # only delete the row we saw if it is still older than what we just computed: it covers fewer
            # games, or it was built with another alpha or cutoff
            stale = or_(RatingFit.n_games < result.n_games, RatingFit.alpha != result.alpha,
                        RatingFit.cutoff_utc != result.cutoff_utc)
            cond = [RatingFit.id == existing.id]
            if has_total:  # a fit without total_points is always replaced; otherwise only when older
                cond.append(stale)
            db.execute(delete(RatingFit).where(*cond))
        stmt = (
            pg_insert(RatingFit)
            .values(
                sport=SPORT, kind=KIND, season=season, week=week, cutoff_utc=result.cutoff_utc,
                alpha=result.alpha, n_plays_pass=result.n_plays["pass"],
                n_plays_rush=result.n_plays["rush"], n_games=result.n_games,
                params_json=_params_json(result, alpha_grid_mse, total_points),
            )
            .on_conflict_do_nothing(constraint="uq_rating_fit_key")
            .returning(RatingFit.id)
        )
        fit_id = db.execute(stmt).scalar()
        if fit_id is None:  # another worker stored this week first: use theirs
            fit_id = db.execute(select(RatingFit.id).where(*_fit_key(season, week))).scalar_one()
            status = "cached"
        else:
            rows = [
                {"fit_id": fit_id, "team": team, "unit": unit,
                 "off_value": result.off[unit][team], "def_value": result.defense[unit][team]}
                for unit in UNITS for team in result.teams
            ]
            db.execute(insert(RatingValue.__table__), rows)
            status = "fitted"
        db.commit()
    except Exception:
        db.rollback()
        raise
    return int(fit_id), status


def ensure_fit(
    db, season: int, week: int, *, alpha: float = ALPHA_SELECTED,
    plays: Optional[pd.DataFrame] = None, games: Optional[pd.DataFrame] = None,
    replace_if_stale: bool = True, min_plays: int = MIN_PLAYS,
    alpha_grid_mse: Optional[dict] = None,
) -> Optional[int]:
    """Id of the stored fit for (season, week), fitting and storing it first if needed.

    A stored fit is reused while it covers every completed game before the week's cutoff and was built with
    this alpha and cutoff; when more games have completed since, or the alpha or schedule cutoff changed
    (stale), it is replaced. Returns None when no fit is possible (no games,
    or fewer than `min_plays` plays per unit). Frames can be passed in so a backtest loads plays once.
    """
    fit_id, _ = _ensure(
        db, season, week, alpha=alpha, plays=plays, games=games,
        replace_if_stale=replace_if_stale, min_plays=min_plays, alpha_grid_mse=alpha_grid_mse)
    return fit_id


def load_fit(db, fit_id: int) -> RatingFitResult:
    """Rebuild the fit dataclass from rating_fits.params_json and rating_values."""
    row = db.get(RatingFit, fit_id)
    if row is None:
        raise LookupError(f"no rating fit with id {fit_id}")
    params = row.params_json or {}
    off: dict[str, dict[str, float]] = {u: {} for u in UNITS}
    defense: dict[str, dict[str, float]] = {u: {} for u in UNITS}
    for v in db.execute(select(RatingValue).where(RatingValue.fit_id == fit_id)).scalars():
        off[v.unit][v.team] = v.off_value
        defense[v.unit][v.team] = v.def_value
    return RatingFitResult(
        cutoff_utc=_utc(row.cutoff_utc), alpha=row.alpha, teams=tuple(sorted(off["pass"])),
        off=off, defense=defense, intercept=dict(params["intercept"]), home=dict(params["home"]),
        a=params["a"], b=params["b"], resid_sd=params["resid_sd"],
        win_coef=params["win_coef"], win_intercept=params["win_intercept"],
        n_pass_pg=params["n_pass_pg"], n_rush_pg=params["n_rush_pg"],
        n_plays={"pass": row.n_plays_pass, "rush": row.n_plays_rush}, n_games=row.n_games,
        n_train_games=params.get("n_train_games", 0), alpha_grid_mse=params.get("alpha_grid_mse"),
        total_points=params.get("total_points"),
    )


def load_total_model(db, fit_id: int) -> Optional[dict]:
    """The stored points model (params_json['total_points']) of a fit, or None when absent."""
    params = db.execute(select(RatingFit.params_json).where(RatingFit.id == fit_id)).scalar()
    model = (params or {}).get("total_points")
    return model if isinstance(model, dict) else None


def latest_fit_id_for_game(db, nflverse_game_id: str) -> Optional[int]:
    """Id of the stored fit for the game's own (season, week), else None."""
    game = db.execute(select(NflverseGame.season, NflverseGame.week)
                      .where(NflverseGame.game_id == nflverse_game_id)).first()
    if game is None or game.week is None:
        return None
    return db.execute(select(RatingFit.id).where(*_fit_key(game.season, game.week))).scalar()


def latest_fit_for_game(db, nflverse_game_id: str) -> Optional[RatingFitResult]:
    """The stored fit for the game's own (season, week): fit on games before that week's first kickoff.

    None when the game is unknown or its week has no stored fit yet (the refresh job owns fitting).
    """
    game = db.execute(select(NflverseGame.season, NflverseGame.week)
                      .where(NflverseGame.game_id == nflverse_game_id)).first()
    if game is None or game.week is None:
        return None
    fit_id = db.execute(select(RatingFit.id).where(*_fit_key(game.season, game.week))).scalar()
    return None if fit_id is None else load_fit(db, fit_id)


def _refresh_one(session_factory: Callable[[], Any], season: int, week: int, min_plays: int) -> str:
    """Runs in a worker thread: its own Session, opened and closed here, never shared."""
    db = session_factory()
    try:
        return _ensure(db, season, week, alpha=ALPHA_SELECTED, plays=None, games=None,
                       replace_if_stale=True, min_plays=min_plays, alpha_grid_mse=None)[1]
    finally:
        db.close()


async def refresh_current_ratings(
    session_factory: Callable[[], Any], now: datetime, *, min_plays: int = MIN_PLAYS,
) -> dict:
    """Make sure every week with a game kicking off in the next 8 days has an up-to-date stored fit.

    The listing Session is closed before any fit starts; each fit runs under `asyncio.to_thread` so
    the event loop stays free, with its own Session.
    """
    now_u = _utc(now)
    db = session_factory()
    try:
        targets = [
            (int(r.season), int(r.week)) for r in db.execute(
                select(NflverseGame.season, NflverseGame.week)
                .where(NflverseGame.season_type.in_(_SEASON_TYPES), NflverseGame.week.is_not(None),
                       NflverseGame.kickoff_utc > now_u,
                       NflverseGame.kickoff_utc <= now_u + timedelta(days=UPCOMING_DAYS))
                .distinct().order_by(NflverseGame.season, NflverseGame.week))
        ]
    finally:
        db.close()

    counts = {"targets": len(targets), "fitted": 0, "cached": 0, "unavailable": 0, "failed": 0}
    for season, week in targets:
        try:
            status = await asyncio.to_thread(_refresh_one, session_factory, season, week, min_plays)
        except Exception:
            logger.exception("lab_ratings_refresh: fit failed for %s week %s", season, week)
            status = "failed"
        counts[status] += 1
    return counts
