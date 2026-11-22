"""Provider-less NBA jobs: the derive job (rollups + derived values) and the ESPN bio backfill.

Both handlers have provider NULL (``provider = None``) on purpose.

Why the derive job has no provider (D-02, decision 3): efficiency and ratings must keep working
when stats.nba.com is disabled or blocked. The job runner drops queued jobs whose provider is
disabled, so a derive job tied to "nba_stats" would stop exactly when the fallback is needed. It
does no network I/O at all: it reads ESPN box scores already stored in our database.

Why the bio job has no provider either: it calls ESPN, not stats.nba.com, so the stats.nba.com
switch must not stop it. Birth dates are what let a stats.nba.com player be linked to an ESPN
player by exact profile (14-05), so it should be able to run first.

How handlers are found: ``get_handler(provider, job_type)`` falls back to the ``(None, job_type)``
entry (src/jobs/registry.py), so a job row with provider NULL reaches these handlers. A provider-less
job never calls ``JobContext.fetch_provider`` (that needs a provider), so ``fetch`` returns its unit
directly.

Job types and partitions:
  nba_derive        season:{label}   label is the ESPN end-year (2026 = the 2025-26 season)
  nba_bio_backfill  bio:nba          one batch of up to 25 players per run

Nothing here is wired into the scheduler or the app: ``register_derive_handlers()`` only adds the
two handlers to the registry when something calls it, and no job is enqueued by this module.

Learner note: a job has two halves. ``fetch`` gathers input and holds no database transaction;
``apply`` writes inside the runner's single short transaction, together with the cursor update, and
never commits. If apply fails nothing half-written remains.
"""
from __future__ import annotations

import asyncio
import re
from datetime import timedelta
from typing import Callable, Optional

from sqlalchemy.orm import Session

from src.config.settings import settings
from src.ingest.sports.nba import NBAParser
from src.jobs.registry import FetchedUnit, JobContext, get_handler, register_handler
from src.nba_analytics import bio, mirror, rollup
from src.nba_analytics.stats_jobs import merge_job_state

JOB_DERIVE = "nba_derive"
JOB_BIO = "nba_bio_backfill"
BIO_PARTITION = "bio:nba"
BIO_BATCH = 25  # players per run; the runner paces repeated runs
SEASON_TYPES = ("REG", "PST")

_SEASON_PARTITION = re.compile(r"season:([0-9]{4})")  # used with fullmatch: no trailing newline slips in
_NBA = NBAParser()


def derive_partition(label: int) -> str:
    return f"season:{int(label)}"


def parse_season_partition(partition_key: Optional[str], now) -> int:
    """The season label in `season:{label}`, or ValueError.

    The text selects which season is rebuilt, so it is checked before any query: a strict regex
    (exactly four digits, nothing else) and a range check from the first tracked season up to
    one past the current ESPN label (the season that starts in the autumn).
    """
    match = _SEASON_PARTITION.fullmatch(partition_key or "")
    if match is None:
        raise ValueError("nba_derive partition must be 'season:<4-digit label>'")
    label = int(match.group(1))
    current = _NBA.current_espn_year((now - timedelta(hours=5)).date())  # US Eastern, approximated
    if not int(settings.nba_first_season) <= label <= current + 1:
        raise ValueError("nba_derive season out of range")
    return label


class NbaDeriveHandler:
    """Rebuild one season's rollups from stored ESPN box scores, then mirror the derived values."""

    # NULL provider so the job still runs when the stats.nba.com feed is disabled or blocked (D-02, decision 3).
    provider = None
    job_type = JOB_DERIVE

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        parse_season_partition(ctx.partition_key, ctx.now())  # reject a bad partition before any work
        return FetchedUnit(payload={}, next_cursor={}, done=True)

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        season = parse_season_partition(ctx.partition_key, ctx.now())
        now = ctx.now()
        rebuilt = rollup.rebuild_season(db, season)
        report: dict = {"rebuild": {k: v for k, v in rebuilt.items() if k != "season"}, "runs": 1}
        for season_type in SEASON_TYPES:
            report[season_type] = mirror.mirror_season(db, season, season_type, now, ctx.job_id)
        merge_job_state(db, ctx.job_id, "derive_report", report, unit)


def _default_fetch_bio():
    return bio.default_fetch_bio()


class NbaBioBackfillHandler:
    """Fill NBA birth dates from ESPN, 25 players per run (the runner paces repeated runs).

    No provider (ESPN, not stats.nba.com). The slow network calls run in `fetch` with no
    transaction held: targets are read in a short session that is closed again, the bios are
    fetched in a worker thread, and `apply` only writes the results inside the runner's
    transaction (14-05: select_bio_targets / fetch_bios / apply_bios).
    """

    provider = None
    job_type = JOB_BIO
    # Injection points for tests (class attributes, like the stats handlers').
    session_factory: Optional[Callable] = None  # default: the app's SessionLocal, imported lazily
    fetch_bio_factory: Callable = staticmethod(_default_fetch_bio)

    def _session(self) -> Session:
        factory = self.session_factory
        if factory is None:
            from src.core.database import SessionLocal
            factory = SessionLocal
        return factory()

    def _check(self, ctx: JobContext) -> None:
        if ctx.partition_key != BIO_PARTITION:
            raise ValueError(f"{self.job_type} partition must be {BIO_PARTITION!r}")

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        self._check(ctx)
        with self._session() as db:  # short read; closed before any network call
            targets = bio.select_bio_targets(db, BIO_BATCH, ctx.now())
        results = []
        if targets:
            fetch_bio = self.fetch_bio_factory()
            results = await asyncio.to_thread(bio.fetch_bios, targets, fetch_bio)
            await ctx.heartbeat()
        return FetchedUnit(payload={"results": results}, next_cursor={}, done=True)

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        self._check(ctx)
        counts = bio.apply_bios(db, unit.payload["results"], ctx.now())
        merge_job_state(db, ctx.job_id, "bio_report", {**counts, "runs": 1}, unit)


HANDLERS = (NbaDeriveHandler, NbaBioBackfillHandler)


def register_derive_handlers() -> None:
    """Register both handlers once; calling it again is a no-op."""
    for cls in HANDLERS:
        if get_handler(None, cls.job_type) is None:
            register_handler(cls())
