"""Parlay resolution job: settle open game parlays leg by leg.

Each leg settles as soon as its own game is decided; the parlay settles only when EVERY leg
is non-pending (a lost leg keeps the parlay open until the last game is final). Push/void legs
drop out and the parlay reprices via parlay.settle_parlay.

I/O is injected (fetch_game_fn, settle_fn) so this module never imports main.py or touches
ESPN. Settlement is per leg (own sport/game/start), so legs need not be pregame (Phase 10).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Optional

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from src.config.settings import settings
from src.core import parlay
from src.core.resolution import (
    is_mlb_final,
    is_ready_to_resolve,
    is_suspension_void,
    is_tied_moneyline,
    is_void,
)
from src.models import Game, Prediction

logger = logging.getLogger(__name__)

SETTLE_BUFFER = timedelta(hours=4)
VOID_WINDOW = timedelta(hours=24)

FetchGameFn = Callable[[str, str], Awaitable[Optional[dict]]]


def _naive_utc(value) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if getattr(value, "tzinfo", None):
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _game_from_row(row: Game) -> dict:
    return {
        "status": {"state": row.state},
        "statusName": None,
        "homeTeam": {"abbreviation": row.home_team_abbr, "score": row.home_score},
        "awayTeam": {"abbreviation": row.away_team_abbr, "score": row.away_score},
        "startTime": None,
    }


def classify_leg(leg, game: Optional[dict], game_row: Optional[Game], now: datetime,
                 mlb_window: timedelta):
    """Return (status, void_reason, home_score, away_score); status 'pending' = undecided."""
    is_mlb = leg.sport == "mlb"
    start = _naive_utc(leg.game_start_time) or (
        _naive_utc(game_row.game_date) if game_row is not None else None
    )
    if start is None:
        return "pending", None, None, None
    window = mlb_window if is_mlb else VOID_WINDOW

    if game is None and not is_mlb and game_row is not None and game_row.state == "post":
        game = _game_from_row(game_row)
    if game is None:
        if now - start >= VOID_WINDOW:
            return "void", "box_unavailable", None, None
        return "pending", None, None, None

    state = (game.get("status") or {}).get("state")
    status_name = game.get("statusName")
    if is_void(state, start, now, window):
        text = f"{status_name or ''} {state or ''}".upper()
        reason = "postponed" if any(t in text for t in ("POSTPON", "CANCEL")) else "not_final"
        return "void", reason, None, None

    if is_mlb:
        suspended = bool(game.get("wasSuspended")) or bool(getattr(game_row, "was_suspended", None))
        if is_suspension_void(
            status_name=status_name,
            was_suspended=suspended,
            state=state,
            scheduled_start=start,
            current_start=_naive_utc(game.get("startTime")),
            now=now,
            window=mlb_window,
        ):
            if now - start >= mlb_window:
                return "void", "suspended", None, None
            return "pending", None, None, None
        if not is_mlb_final(status_name):
            return "pending", None, None, None

    home = game.get("homeTeam") or {}
    away = game.get("awayTeam") or {}
    home_score = home.get("score") or 0
    away_score = away.get("score") or 0

    if is_mlb and is_tied_moneyline(leg.market, home_score, away_score):
        return "void", "tie", home_score, away_score
    if not is_ready_to_resolve(state, start, now, SETTLE_BUFFER):
        return "pending", None, None, None

    result = parlay.leg_result(
        leg.market, leg.pick, home.get("abbreviation") or "", away.get("abbreviation") or "",
        home_score, away_score, leg.line,
    )
    if result is None:
        return "void", "line_missing", home_score, away_score
    return result, None, home_score, away_score


async def resolve_parlay_predictions(session_factory, *, fetch_game_fn: FetchGameFn,
                                     settle_fn, now: Optional[datetime] = None) -> int:
    """Settle open parlays. Returns the number of parlays fully settled."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    mlb_window = timedelta(hours=settings.mlb_suspended_void_after_hours)
    db = session_factory()
    settled = 0
    cache: dict[tuple[str, str], Optional[dict]] = {}
    try:
        ids = [
            r[0]
            for r in db.execute(
                select(Prediction.id).where(
                    Prediction.prediction_type == "parlay", Prediction.resolved_at.is_(None)
                )
            ).all()
        ]
        for pid in ids:
            try:
                pred = db.execute(
                    select(Prediction)
                    .where(Prediction.id == pid)
                    .options(selectinload(Prediction.parlay_legs), selectinload(Prediction.users))
                ).scalar_one_or_none()
                if pred is None or pred.resolved_at is not None:
                    continue

                changed = False
                for leg in pred.parlay_legs:
                    if leg.leg_status not in (None, "pending"):
                        continue
                    start = _naive_utc(leg.game_start_time)
                    if start is not None and (now - start) < SETTLE_BUFFER:
                        continue
                    key = (leg.sport, str(leg.game_id))
                    if key not in cache:
                        try:
                            cache[key] = await fetch_game_fn(leg.sport, str(leg.game_id))
                        except Exception:
                            logger.warning("parlay fetch failed for %s", key, exc_info=True)
                            cache[key] = None
                    game_row = db.execute(
                        select(Game).where(Game.sport == leg.sport, Game.espn_id == str(leg.game_id))
                    ).scalars().first()
                    status, reason, hs, as_ = classify_leg(leg, cache[key], game_row, now, mlb_window)
                    if status == "pending":
                        continue
                    leg.leg_status = status
                    leg.void_reason = reason
                    leg.home_score_final = hs
                    leg.away_score_final = as_
                    leg.settled_at = now
                    changed = True

                legs = list(pred.parlay_legs)
                if any(l.leg_status in (None, "pending") for l in legs):
                    if changed:
                        db.commit()  # persist per-leg results while the parlay stays open
                    continue

                result = parlay.settle_parlay(
                    [{"game_key": f"{l.sport}:{l.game_id}", "decimal": l.decimal_at_pick,
                      "status": l.leg_status} for l in legs],
                    pred.wager_amount or 0,
                )
                claimed = db.query(Prediction).filter(
                    Prediction.id == pred.id, Prediction.resolved_at.is_(None)
                ).update({"resolved_at": now}, synchronize_session=False)
                if claimed != 1:
                    db.rollback()
                    continue
                pred.resolved_at = now
                pred.is_correct = result["is_correct"]
                pred.points_awarded = result["points"]
                pred.parlay_decimal_final = result["decimal_final"]
                if result["is_correct"] is None:
                    pred.void_reason = result["void_reason"]
                owner = pred.users[0] if pred.users else None
                if owner is not None and settle_fn is not None:
                    settle_fn(db, owner, pred)
                db.commit()
                settled += 1
            except Exception:
                logger.exception("Parlay resolution failed for prediction %s", pid)
                db.rollback()
    finally:
        db.close()
    return settled
