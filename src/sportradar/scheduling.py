"""Sportradar daily check, gated enqueue, handler registration and a manual enqueue entry point.

Nothing here runs unless sportradar_enabled and an API key are both set. Handlers never commit;
only the enqueue helpers do. The key is only tested for truthiness and never printed or logged.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import select, update

from src.config.settings import settings
from src.jobs.registry import FetchedUnit, JobContext, get_handler, register_handler
from src.jobs.runner import enqueue_job
from src.models import ProviderJob
from src.providers.sportradar.adapter import parse_partition
from src.sportradar.identity import relink_quarantined
from src.sportradar.jobs import (
    PROVIDER, SPORT, SPORTRADAR_MAX_ATTEMPTS, SportradarReferenceHandler, SportradarSeasonHandler,
    merge_job_state)

CHECK_JOB = "sportradar_check"
REFERENCE_MAX_AGE = timedelta(days=30)
SEASON_MAX_AGE = timedelta(days=7)
DISABLED_MESSAGE = "disabled: set SPORTRADAR_ENABLED and SPORTRADAR_API_KEY"


def current_season_year(d: date) -> int:
    return d.year if d.month >= 10 else d.year - 1


def enqueue_or_rearm(db, job_type: str, partition: str, now: Optional[datetime] = None) -> bool:
    """Enqueue a Sportradar job, or re-queue this partition's exhausted failed row.

    Sportradar jobs get one attempt per run (SPORTRADAR_MAX_ATTEMPTS) so a rejected key or an
    exhausted quota is never hammered. The shared runner counts a failed row as active, so an
    exhausted row would otherwise block every later enqueue of that partition for good. A new
    request (the daily check, or the manual entry point) is a fresh run: the failed row goes
    back to queued with attempts reset and its cursor kept, so a season import resumes where it
    stopped. Only Sportradar enqueues use this; the shared runner is unchanged. Caller commits.
    """
    now = now or datetime.utcnow()
    failed = db.execute(select(ProviderJob).where(
        ProviderJob.provider == PROVIDER, ProviderJob.job_type == job_type,
        ProviderJob.partition_key == partition, ProviderJob.status == "failed")).scalars().first()
    if failed is not None and (failed.attempts or 0) >= (failed.max_attempts or 0):
        result = db.execute(
            update(ProviderJob)
            .where(ProviderJob.id == failed.id, ProviderJob.status == "failed")
            .values(status="queued", attempts=0, max_attempts=SPORTRADAR_MAX_ATTEMPTS, run_after=now,
                    last_error=None, lease_owner=None, lease_expires_at=None, finished_at=None,
                    updated_at=now)
            .execution_options(synchronize_session=False))
        if result.rowcount == 1:
            return True
    _, created = enqueue_job(db, PROVIDER, job_type, partition,
                             max_attempts=SPORTRADAR_MAX_ATTEMPTS, now=now)
    return created


def is_enabled_and_configured() -> bool:
    """The single definition of 'on': flag set and a non-empty key (truthiness only)."""
    return bool(settings.sportradar_enabled and settings.sportradar_api_key)


class SportradarCheckHandler:
    provider = PROVIDER
    job_type = CHECK_JOB

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        # Approximates the US Eastern date without a tz database: UTC - 5h, then yesterday.
        day = ((ctx.now() - timedelta(hours=5)).date() - timedelta(days=1)).isoformat()
        batch = await ctx.fetch_provider("fetch_analytics", sport=SPORT, partition_key="check:all",
                                         cursor={"date": day})
        await ctx.heartbeat()
        return FetchedUnit(payload={"rows": list(batch.rows)}, next_cursor={}, done=True)

    @staticmethod
    def _succeeded_since(db, job_type: str, partition: str, since: Optional[datetime]) -> bool:
        stmt = select(ProviderJob.id).where(
            ProviderJob.provider == PROVIDER, ProviderJob.job_type == job_type,
            ProviderJob.partition_key == partition, ProviderJob.status == "succeeded")
        if since is not None:
            stmt = stmt.where(ProviderJob.finished_at >= since)
        return db.execute(stmt.limit(1)).first() is not None

    def apply(self, ctx: JobContext, db, unit: FetchedUnit) -> None:
        now = ctx.now()
        rows = unit.payload["rows"]
        closed = sum(1 for r in rows if r.get("status") == "closed")
        merge_job_state(db, ctx.job_id, "check_report", {"closed_games": closed, "total_games": len(rows)}, unit)
        # The app roster moves daily; re-check quarantined players against it (stored data only).
        merge_job_state(db, ctx.job_id, "relink_report", relink_quarantined(db, now=now), unit)

        def enqueue(job_type: str, partition: str) -> None:
            enqueue_or_rearm(db, job_type, partition, now)

        if not self._succeeded_since(db, "sportradar_reference", "reference:all", now - REFERENCE_MAX_AGE):
            enqueue("sportradar_reference", "reference:all")
            return
        year = current_season_year(now.date())
        season = "sportradar_season"
        if not self._succeeded_since(db, season, f"season:{year}:REG", now - SEASON_MAX_AGE):
            enqueue(season, f"season:{year}:REG")
        if not self._succeeded_since(db, season, f"season:{year - 1}:REG", None):
            enqueue(season, f"season:{year - 1}:REG")
        if 4 <= now.month <= 7 and not self._succeeded_since(db, season, f"season:{year}:PST", now - SEASON_MAX_AGE):
            enqueue(season, f"season:{year}:PST")


def _enqueue(session_factory, job_type: str, partition: str, now=None) -> Optional[bool]:
    """None when disabled or keyless (before any session opens); else whether a job was created."""
    if not is_enabled_and_configured():
        return None
    with session_factory() as db:
        created = enqueue_or_rearm(db, job_type, partition, now)
        db.commit()
    return created


def enqueue_sportradar_check(session_factory, now=None) -> bool:
    """Scheduler entry point; a no-op unless Sportradar is enabled and keyed."""
    return bool(_enqueue(session_factory, CHECK_JOB, "check:all", now))


HANDLERS = (SportradarReferenceHandler, SportradarSeasonHandler, SportradarCheckHandler)


def register() -> None:
    for cls in HANDLERS:
        if get_handler(PROVIDER, cls.job_type) is None:
            register_handler(cls())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.sportradar.scheduling")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("reference")
    sub.add_parser("check")
    sub.add_parser("relink", help="re-check quarantined players against the app roster (no API calls)")
    season = sub.add_parser("season")
    season.add_argument("year", type=int)
    season.add_argument("type")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0
    if args.command == "relink":
        from src.core.database import SessionLocal
        with SessionLocal() as db:
            counts = relink_quarantined(db)
            db.commit()
        print(f"checked {counts['checked']}, linked {counts['linked']}, "
              f"still quarantined {counts['still_quarantined']}")
        return 0
    if args.command == "reference":
        job_type, partition = "sportradar_reference", "reference:all"
    elif args.command == "check":
        job_type, partition = CHECK_JOB, "check:all"
    else:
        job_type, partition = "sportradar_season", f"season:{args.year}:{args.type}"
    try:
        parse_partition(partition)
    except ValueError:
        print("invalid arguments")
        return 2
    from src.core.database import SessionLocal
    created = _enqueue(SessionLocal, job_type, partition)
    print(DISABLED_MESSAGE if created is None else "queued" if created else "already queued")
    return 0


if __name__ == "__main__":
    sys.exit(main())
