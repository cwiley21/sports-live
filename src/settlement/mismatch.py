"""D-08 final-score mismatch comparator (non-authoritative).

Compares another provider's final scores with ESPN's FINAL games rows and logs disagreements in
settlement_mismatches. It reads games, makes no ESPN or network call, and writes ONLY
settlement_mismatches and settlement_mismatch_events. Settlement itself never reads this table
(D-07): nothing here can change a prediction's outcome.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from src.jobs.registry import FetchedUnit, JobContext, get_handler, register_handler
from src.linking.keys import resolve_internal
from src.models import Game, SettlementMismatch, SettlementMismatchEvent
from src.providers import registry as provider_registry
from src.providers.base import SCORES

logger = logging.getLogger(__name__)

STATUSES = ("open", "acknowledged", "dismissed")
_TRANSITIONS = {
    ("open", "acknowledged"), ("open", "dismissed"), ("acknowledged", "dismissed"),
    ("acknowledged", "open"), ("dismissed", "open"),
}


class MismatchNotFound(Exception):
    pass


class MismatchTransitionError(Exception):
    pass


def _utcnow() -> datetime:
    return datetime.utcnow()


def final_hash(provider_game_key, home_score, away_score) -> str:
    return hashlib.sha256(f"{provider_game_key}|{home_score}|{away_score}".encode("utf-8")).hexdigest()


def _is_final(game: Game) -> bool:
    return (game.state == "post" or bool(game.completed)) \
        and game.home_score is not None and game.away_score is not None


def compare_finals_once(db: Session, provider: str, sport: str, finals, now: Optional[datetime] = None) -> dict:
    """Compare `finals` (FinalScore objects) with ESPN's final rows. Flushes; the caller commits."""
    now = now or _utcnow()
    counts = {"compared": 0, "inserted": 0, "skipped_unlinked": 0, "skipped_not_final": 0, "agreed": 0}
    for final in finals:
        ref = resolve_internal(db, provider, sport, "game", final.provider_game_key)
        if ref is None or ref.kind != "espn":
            counts["skipped_unlinked"] += 1
            continue
        game = db.execute(select(Game).where(Game.sport == sport, Game.espn_id == ref.id)).scalar_one_or_none()
        if game is None or not _is_final(game):
            counts["skipped_not_final"] += 1
            continue
        counts["compared"] += 1
        if (game.home_score, game.away_score) == (final.home_score, final.away_score):
            counts["agreed"] += 1
            continue
        digest = final_hash(final.provider_game_key, final.home_score, final.away_score)
        exists = db.execute(select(SettlementMismatch.id).where(
            SettlementMismatch.sport == sport, SettlementMismatch.espn_game_id == game.espn_id,
            SettlementMismatch.other_provider == provider, SettlementMismatch.other_final_hash == digest,
        )).first()
        if exists is not None:
            continue
        try:
            with db.begin_nested():
                db.add(SettlementMismatch(
                    sport=sport, espn_game_id=game.espn_id, other_provider=provider,
                    other_provider_game_key=final.provider_game_key, other_final_hash=digest,
                    espn_home_score=game.home_score, espn_away_score=game.away_score,
                    other_home_score=final.home_score, other_away_score=final.away_score,
                    home_label=final.home_label or game.home_team_abbr,
                    away_label=final.away_label or game.away_team_abbr,
                    status="open", detected_at=now, updated_at=now))
            counts["inserted"] += 1
        except Exception as exc:  # unique race lost to a concurrent run: the row exists
            if type(exc).__name__ != "IntegrityError":
                raise
    db.flush()
    return counts


def set_mismatch_status(db: Session, mismatch_id: int, new_status: str,
                        actor_user_id: Optional[int] = None, now: Optional[datetime] = None) -> SettlementMismatch:
    """Reversible compare-and-set status change with an audit event. Flushes; caller commits."""
    now = now or _utcnow()
    if new_status not in STATUSES:
        raise MismatchTransitionError(f"unknown status {new_status!r}")
    row = db.get(SettlementMismatch, mismatch_id)
    if row is None:
        raise MismatchNotFound(mismatch_id)
    db.refresh(row)
    current = row.status
    if (current, new_status) not in _TRANSITIONS:
        raise MismatchTransitionError(f"{current} -> {new_status} is not allowed")
    result = db.execute(update(SettlementMismatch).where(
        SettlementMismatch.id == mismatch_id, SettlementMismatch.status == current,
    ).values(status=new_status, updated_by=actor_user_id, updated_at=now)
        .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise MismatchTransitionError("status changed concurrently")
    db.add(SettlementMismatchEvent(mismatch_id=mismatch_id, from_status=current, to_status=new_status,
                                   actor_user_id=actor_user_id, created_at=now))
    db.flush()
    db.refresh(row)
    return row


def _iso(value):
    return value.isoformat() if value is not None else None


def list_mismatches(db: Session, status: Optional[str] = None) -> list:
    if status is not None and status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    query = select(SettlementMismatch).order_by(SettlementMismatch.detected_at.desc(), SettlementMismatch.id.desc())
    if status is not None:
        query = query.where(SettlementMismatch.status == status)
    return [{
        "id": m.id, "sport": m.sport, "espn_game_id": m.espn_game_id,
        "home_label": m.home_label, "away_label": m.away_label,
        "other_provider": m.other_provider,
        "espn_final": {"home_score": m.espn_home_score, "away_score": m.espn_away_score},
        "other_final": {"home_score": m.other_home_score, "away_score": m.other_away_score},
        "status": m.status, "detected_at": _iso(m.detected_at),
        "updated_by": m.updated_by, "updated_at": _iso(m.updated_at),
    } for m in db.execute(query).scalars()]


class CompareFinalsHandler:
    """Generic by job_type: any provider with SCORES and fetch_final_scores can be compared."""

    job_type = "compare_finals"
    provider = None

    @staticmethod
    def _parse(ctx: JobContext):
        sport, _, provider = (ctx.partition_key or "").partition(":")
        if not sport or not provider:
            raise ValueError("compare_finals partition_key must be '<sport>:<provider>'")
        try:
            spec = provider_registry.get_provider(provider)
            if ctx.provider is None or provider_registry.get_provider(ctx.provider).key != spec.key:
                raise ValueError("compare_finals partition provider does not match the job provider")
        except KeyError as exc:
            raise ValueError(f"compare_finals: unknown provider {provider!r}") from exc
        if SCORES not in spec.capabilities:
            raise ValueError(f"{spec.key} does not advertise the scores capability")
        return sport, spec

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        sport, spec = self._parse(ctx)
        finals = await ctx.fetch_provider("fetch_final_scores", sport=sport)
        return FetchedUnit(payload={"sport": sport, "provider": spec.key, "finals": list(finals or [])},
                           next_cursor={}, done=True)

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        payload = unit.payload
        counts = compare_finals_once(db, payload["provider"], payload["sport"], payload["finals"], ctx.now())
        logger.info("compare_finals %s/%s: %s", payload["provider"], payload["sport"], counts)


def register() -> None:
    if get_handler(None, CompareFinalsHandler.job_type) is None:
        register_handler(CompareFinalsHandler())
