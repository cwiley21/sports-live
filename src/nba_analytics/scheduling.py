"""NBA analytics scheduling: gated daily enqueue helpers, handler registration and a backfill CLI.

Nothing here makes a network call. The enqueue helpers only insert `provider_jobs` rows; the job
runner executes them later (stats.nba.com units at the polite pace, ESPN bios 25 players a run).

Every automatic job is OFF by default (settings default False in code):

  nba_stats_enabled          daily stats.nba.com check (the `nba_stats_check` job)
  nba_derive_enabled         daily local derive job (no network; rebuilds rollups + derived mirror)
  nba_bio_backfill_enabled   daily ESPN bio backfill (calls ESPN)

main.py only adds a scheduler job when its setting is on, and each enqueue helper checks the flag
again before it opens a database session, so a disabled job can neither be scheduled nor enqueued.

Why the derive job is not tied to `nba_stats_enabled`: derived efficiency and ratings are the
fallback (D-02) for when stats.nba.com is switched off or blocked, so the derive job has provider
NULL and its own switch. Otherwise the fallback would stop exactly when it is needed.

The backfill CLI is a manual operator tool: it is NOT gated by `nba_derive_enabled` (running it is
the opt-in), but its stats.nba.com jobs are queued only when `nba_stats_enabled` is true.

  uv run --no-sync python -m src.nba_analytics.scheduling backfill --from 2017 --to 2026 [--dry-run]
  uv run --no-sync python -m src.nba_analytics.scheduling derive --season 2026 [--dry-run]

Learner note (why "re-arm"): the shared runner treats a failed row as still active, so a job that
failed once and used up its attempts would block every later enqueue of the same partition forever.
A new request is a fresh run, so `enqueue_or_rearm` puts the failed row back in the queue instead.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from typing import Optional

from sqlalchemy import select, update

from src.config.settings import settings
from src.jobs.runner import enqueue_job
from src.models import ProviderJob
from src.nba_analytics import derive_jobs, season, stats_jobs

STATS_PROVIDER = stats_jobs.PROVIDER
STATS_CHECK_JOB = stats_jobs.JOB_CHECK
DERIVE_JOB = derive_jobs.JOB_DERIVE
BIO_JOB = derive_jobs.JOB_BIO
SEASON_TYPES = ("REG", "PST")

# A job spec is (provider, job_type, partition, max_attempts); max_attempts None = the app default.
JobSpec = tuple


def _provider_clause(provider: Optional[str]):
    """`provider IS NULL` for provider-less jobs: `= NULL` never matches in SQL."""
    return ProviderJob.provider.is_(None) if provider is None else ProviderJob.provider == provider


def enqueue_or_rearm(db, provider: Optional[str], job_type: str, partition: str,
                     now: Optional[datetime] = None, max_attempts: Optional[int] = None) -> bool:
    """Enqueue a job, or re-queue this partition's exhausted failed row. Caller commits.

    Returns True when a job was queued (new, or a failed row put back), False when an active one
    already exists. The cursor of a re-armed row is kept so a per-team unit resumes where it stopped.
    """
    now = now or datetime.utcnow()
    failed = db.execute(select(ProviderJob).where(
        _provider_clause(provider), ProviderJob.job_type == job_type,
        ProviderJob.partition_key == partition, ProviderJob.status == "failed")).scalars().first()
    if failed is not None and (failed.attempts or 0) >= (failed.max_attempts or 0):
        result = db.execute(
            update(ProviderJob)
            .where(ProviderJob.id == failed.id, ProviderJob.status == "failed")
            .values(status="queued", attempts=0,
                    max_attempts=max_attempts or settings.provider_job_default_max_attempts,
                    run_after=now, last_error=None, lease_owner=None, lease_expires_at=None,
                    finished_at=None, updated_at=now)
            .execution_options(synchronize_session=False))
        if result.rowcount == 1:
            return True
    _, created = enqueue_job(db, provider, job_type, partition, max_attempts=max_attempts, now=now)
    return created


# ------------------------------------------------------------------ daily scheduler entry points

def enqueue_nba_stats_check(session_factory, now: Optional[datetime] = None) -> Optional[bool]:
    """Scheduler entry point. None (and no session opened) when the feed is off or out of season."""
    if not settings.nba_stats_enabled or not season.in_season(now):
        return None
    with session_factory() as db:
        created = enqueue_or_rearm(db, STATS_PROVIDER, STATS_CHECK_JOB, stats_jobs.CHECK_PARTITION, now,
                                   max_attempts=stats_jobs.NBA_STATS_MAX_ATTEMPTS)
        db.commit()
    return created


def enqueue_nba_derive(session_factory, now: Optional[datetime] = None) -> Optional[list]:
    """Scheduler entry point for the two provider-less jobs, each behind its own switch.

    Returns None (before any session opens) when out of season or both switches are off; else the
    list of job types that were newly queued. Not tied to nba_stats_enabled (see the module note).
    """
    want_derive = bool(settings.nba_derive_enabled)
    want_bio = bool(settings.nba_bio_backfill_enabled)
    if not (want_derive or want_bio) or not season.in_season(now):
        return None
    queued = []
    with session_factory() as db:
        if want_derive:
            partition = derive_jobs.derive_partition(season.current_label(now))
            if enqueue_or_rearm(db, None, DERIVE_JOB, partition, now):
                queued.append(DERIVE_JOB)
        if want_bio:
            if enqueue_or_rearm(db, None, BIO_JOB, derive_jobs.BIO_PARTITION, now):
                queued.append(BIO_JOB)
        db.commit()
    return queued


def register() -> None:
    """Register the stats and derive handlers and install the real postseason test. Idempotent.

    Registering handlers only makes the runner able to run a job that someone queued; it queues
    nothing and calls nothing. (The runner still skips nba_stats jobs while the provider is disabled.)
    """
    stats_jobs.register_stats_handlers()
    derive_jobs.register_derive_handlers()
    stats_jobs.NbaStatsCheckHandler.postseason_fn = staticmethod(season.postseason_active)


# ------------------------------------------------------------------ backfill planning and CLI

def season_job_specs(label: int, season_type: str) -> list[JobSpec]:
    """The stats.nba.com jobs for one season and type: two season units and three per-team units."""
    specs = [(STATS_PROVIDER, stats_jobs.JOB_SEASON, stats_jobs.season_partition(label, season_type, ep),
              stats_jobs.NBA_STATS_MAX_ATTEMPTS) for ep in stats_jobs.SEASON_ENDPOINTS]
    specs += [(STATS_PROVIDER, stats_jobs.JOB_TEAM_UNIT, stats_jobs.team_partition(label, season_type, ep),
               stats_jobs.NBA_STATS_MAX_ATTEMPTS) for ep in stats_jobs.TEAM_ENDPOINTS]
    return specs


def backfill_plan(first: int, last: int, now: Optional[datetime] = None,
                  stats_enabled: Optional[bool] = None) -> list[JobSpec]:
    """Jobs for the labels first..last: a derive job always, stats.nba.com jobs only when enabled.

    The current season's postseason units are included only once the postseason window has opened.
    """
    stats_enabled = settings.nba_stats_enabled if stats_enabled is None else stats_enabled
    lo, hi = season.label_bounds(settings.nba_first_season, now)
    if first > last or first < lo or last > hi:
        raise ValueError(f"seasons must satisfy {lo} <= from <= to <= {hi}")
    current = season.current_label(now)
    specs: list[JobSpec] = []
    for label in range(first, last + 1):
        specs.append((None, DERIVE_JOB, derive_jobs.derive_partition(label), None))
        if not stats_enabled:
            continue
        for season_type in SEASON_TYPES:
            if season_type == "PST" and label == current and not season.postseason_active(now):
                continue
            specs.extend(season_job_specs(label, season_type))
    return specs


def enqueue_specs(session_factory, specs: list[JobSpec], now: Optional[datetime] = None) -> dict:
    """Queue every spec (re-arming exhausted failures); returns counts. One commit at the end."""
    queued = already = 0
    with session_factory() as db:
        for provider, job_type, partition, max_attempts in specs:
            if enqueue_or_rearm(db, provider, job_type, partition, now, max_attempts):
                queued += 1
            else:
                already += 1
        db.commit()
    return {"queued": queued, "already_queued": already}


def _print_specs(specs: list[JobSpec]) -> None:
    for provider, job_type, partition, _ in specs:
        print(f"  {provider or '-':9} {job_type:20} {partition}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m src.nba_analytics.scheduling")
    sub = parser.add_subparsers(dest="command", required=True)
    bf = sub.add_parser("backfill", help="queue derive jobs (and stats jobs if nba_stats_enabled)")
    bf.add_argument("--from", dest="first", type=int, default=None)
    bf.add_argument("--to", dest="last", type=int, default=None)
    dv = sub.add_parser("derive", help="queue one derive job")
    dv.add_argument("--season", type=int, required=True)
    for p in (bf, dv):
        p.add_argument("--dry-run", action="store_true", help="print the jobs; open no database session")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0
    lo, hi = season.label_bounds(settings.nba_first_season)
    try:
        if args.command == "backfill":
            specs = backfill_plan(args.first if args.first is not None else lo,
                                  args.last if args.last is not None else hi)
        else:
            specs = backfill_plan(args.season, args.season, stats_enabled=False)
    except ValueError as exc:
        print(f"invalid arguments: {exc}")
        return 2
    if args.command == "backfill" and not settings.nba_stats_enabled:
        print("nba_stats_enabled is false: queueing derive jobs only (no stats.nba.com jobs)")
    if args.dry_run:
        print(f"dry run: {len(specs)} job(s), nothing queued")
        _print_specs(specs)
        return 0
    from src.core.database import SessionLocal
    counts = enqueue_specs(SessionLocal, specs)
    print(f"queued {counts['queued']}, already queued {counts['already_queued']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
