"""SGP resolution job: settle open SGP predictions from stored box scores.

Reads only the DB (Game / PlayerGameStat). Bankroll effects and inline box ingest are
injected (settle_fn, ingest_fn) so this module never imports main.py or touches ESPN.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Awaitable, Callable, Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from src.config.settings import settings
from src.core import sgp
from src.core.resolution import is_ready_to_resolve
from src.ingest.parse_util import fold_name
from src.models import Game, Player, PlayerGameStat, PlayerProp, Prediction

logger = logging.getLogger(__name__)

VOID_WINDOW = timedelta(hours=24)

SettleFn = Callable[[Session, object, Prediction], None]
IngestFn = Callable[[Session, str, str], Awaitable[None]]


def _claim_entry(db: Session, pid: int, now: datetime) -> bool:
    """Atomically claim an open SGP for finalization (UPDATE ... WHERE resolved_at IS NULL).

    The UPDATE locks the row. Under READ COMMITTED a waiting runner rechecks WHERE
    after the winner commits and sees rowcount 0, so only the winner settles it.
    """
    result = db.execute(
        update(Prediction)
        .where(
            Prediction.id == pid,
            Prediction.resolved_at.is_(None),
            Prediction.prediction_type == "sgp",
        )
        .values(resolved_at=now)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def _void_entry(pred: Prediction, reason: str, now: datetime) -> None:
    pred.resolved_at = now
    pred.void_reason = reason
    pred.is_correct = None
    pred.points_awarded = 0
    pred.sgp_total_multiplier = 1.0
    for leg in pred.sgp_picks:
        if leg.leg_status in (None, "pending"):
            leg.leg_status = "void"
            leg.void_reason = reason
            leg.is_correct = None
            leg.settled_at = now


def _stat_rows(db: Session, game: Game) -> list[tuple[PlayerGameStat, Player]]:
    return list(
        db.execute(
            select(PlayerGameStat, Player)
            .join(Player, Player.id == PlayerGameStat.player_id)
            .where(PlayerGameStat.game_id == game.id)
        ).all()
    )


def _find_row(rows, leg_espn_id, leg_name):
    if leg_espn_id:
        for stat, player in rows:
            if str(player.espn_id) == str(leg_espn_id):
                return stat
    # legacy, predates D-01 (Phase 11): name-only fallback is a settlement input; do not extend or add callers
    folded = fold_name(leg_name)
    if not folded:
        return None
    matches = [s for s, p in rows if (p.search_name or fold_name(p.name)) == folded]
    return matches[0] if len(matches) == 1 else None


def _settle_leg(db: Session, pred: Prediction, leg, rows, now: datetime) -> None:
    stat_type, line, name = leg.stat_type, leg.line, leg.player_name
    if stat_type is None or line is None:  # legacy leg: use the referenced props row
        prop = db.get(PlayerProp, leg.player_prop_id) if leg.player_prop_id else None
        if prop is None:
            _void_leg(leg, "legacy_line_missing", now)
            return
        stat_type, line, name = prop.stat_type, prop.line, prop.player_name

    row = _find_row(rows, leg.player_espn_id, name)
    if row is None or row.did_not_play:
        _void_leg(leg, "dnp", now)
        return
    value = sgp.stat_value(pred.sport, stat_type, lambda c: getattr(row, c, None))
    if value is None:
        _void_leg(leg, "no_stat", now)
        return
    status = sgp.evaluate_leg(leg.pick, line, value)
    leg.actual_value = value
    leg.leg_status = status
    leg.void_reason = "push" if status == "void" else None
    leg.is_correct = None if status == "void" else status == "hit"
    leg.settled_at = now


def _void_leg(leg, reason: str, now: datetime) -> None:
    leg.leg_status = "void"
    leg.void_reason = reason
    leg.is_correct = None
    leg.settled_at = now


async def resolve_sgp_predictions(
    session_factory,
    now: Optional[datetime] = None,
    settle_fn: Optional[SettleFn] = None,
    ingest_fn: Optional[IngestFn] = None,
    max_inline_ingests: int = 5,
) -> int:
    """Settle open SGPs. Returns the number of entries finalized (including voids)."""
    now = now or datetime.utcnow()
    db = session_factory()
    finalized = 0
    ingests = 0
    try:
        ids = [
            r[0]
            for r in db.execute(
                select(Prediction.id).where(
                    Prediction.prediction_type == "sgp", Prediction.resolved_at.is_(None)
                )
            ).all()
        ]
        for pid in ids:
            try:
                pred = db.execute(
                    select(Prediction)
                    .where(Prediction.id == pid)
                    .options(selectinload(Prediction.sgp_picks), selectinload(Prediction.users))
                ).scalar_one_or_none()
                if pred is None or pred.resolved_at is not None:
                    continue

                game = db.execute(
                    select(Game).where(Game.sport == pred.sport, Game.espn_id == str(pred.game_id))
                ).scalar_one_or_none()
                start = pred.game_start_time or (game.game_date if game else None)
                window = VOID_WINDOW
                if pred.sport == "mlb":
                    window = timedelta(hours=settings.mlb_suspended_void_after_hours)
                elapsed24 = start is not None and now >= start + VOID_WINDOW

                done = False
                lost_claim = False
                if game is None:
                    if elapsed24:
                        if _claim_entry(db, pid, now):
                            _void_entry(pred, "box_unavailable", now)
                            done = True
                        else:
                            lost_claim = True
                elif game.state in ("postponed", "canceled", "stale", "excluded"):
                    if _claim_entry(db, pid, now):
                        _void_entry(pred, game.state, now)
                        done = True
                    else:
                        lost_claim = True
                elif game.state != "post":
                    if start is not None and now >= start + window:
                        if _claim_entry(db, pid, now):
                            _void_entry(pred, "not_final_24h", now)
                            done = True
                        else:
                            lost_claim = True
                elif start is not None and not is_ready_to_resolve("post", start, now):
                    pass  # inside settle buffer: wait
                else:
                    rows = _stat_rows(db, game) if game.box_ingested_at else []
                    if (game.box_ingested_at is None or not rows) and ingest_fn is not None \
                            and ingests < max_inline_ingests:
                        ingests += 1
                        # No transaction may sit open across the ESPN await: the server
                        # kills sessions idle in a transaction. Objects reload on use.
                        ingest_sport, ingest_game_id = pred.sport, str(pred.game_id)
                        db.rollback()
                        await ingest_fn(db, ingest_sport, ingest_game_id)
                        db.refresh(game)
                        rows = _stat_rows(db, game) if game.box_ingested_at else []
                    if game.box_ingested_at is None or not rows:
                        if elapsed24:
                            if _claim_entry(db, pid, now):
                                _void_entry(pred, "box_unavailable", now)
                                done = True
                            else:
                                lost_claim = True
                    else:
                        if _claim_entry(db, pid, now):
                            _settle_entry(db, pred, rows, now, settle_fn)
                            done = True
                        else:
                            lost_claim = True

                if lost_claim:
                    db.rollback()  # another runner finalized it first; nothing to do
                elif done:
                    db.commit()
                    finalized += 1
                else:
                    db.rollback()
            except Exception:
                logger.exception("SGP resolution failed for prediction %s", pid)
                db.rollback()
    finally:
        db.close()
    return finalized


def _settle_entry(db, pred, rows, now, settle_fn) -> None:
    legs = list(pred.sgp_picks)
    for leg in legs:
        _settle_leg(db, pred, leg, rows, now)
    result = sgp.settle_entry(pred.play_type, [leg.leg_status for leg in legs])
    pred.sgp_hits = result.hits
    pred.sgp_effective_legs = result.effective_legs
    pred.sgp_total_multiplier = result.total_multiplier
    pred.resolved_at = now
    if result.status == "refund":
        pred.is_correct = None
        pred.points_awarded = 0
        pred.void_reason = "flex_below_3_legs" if pred.play_type == "flex" and result.note \
            else "too_few_legs"
        return
    pred.points_awarded = result.profit(pred.wager_amount or 0)
    pred.is_correct = result.status == "win"
    owner = pred.users[0] if pred.users else None
    if settle_fn is not None and owner is not None and pred.points_awarded != 0:
        settle_fn(db, owner, pred)
