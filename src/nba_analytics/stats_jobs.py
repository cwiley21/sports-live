"""stats.nba.com job handlers: fetch through the nba_stats adapter, apply through stats_writers.

Four job types, all provider "nba_stats":
  nba_stats_season     season:{label}:{REG|PST}:{leaguedashteamstats|leaguedashplayerstats}
  nba_stats_team_unit  season:{label}:{type}:{leaguedashlineups|teamplayeronoffdetails|shotchartdetail}:team:all
                       (the cursor walks the 30 teams, one team per unit; a concrete :team:{id} is one unit)
  nba_stats_identity   identity:player:{person_id}
  nba_stats_check      check:all (daily; apply enqueues the children, no network)

Why fetch and apply are separate: fetch talks to the network and holds no database session; apply
runs inside the runner's transaction together with the cursor write and never commits. If apply
fails nothing half-written remains and the same unit can be retried from the saved cursor.

Failure semantics (research Pitfall 12): a 429 (ProviderThrottled) defers the job and consumes no
attempt. Everything else propagates so the runner records the failure and provider health shows
it: a 403 block (StatsNbaBlocked), a timeout, a 5xx and schema drift (ValueError) all fail the
unit. Jobs get one attempt per run; the client already paces requests and opens a breaker.

Nothing here logs row values.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Callable, Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from src.config.settings import settings
from src.ingest.sports.nba import NBAParser
from src.jobs.registry import BudgetRefused, FetchedUnit, JobContext, get_handler, register_handler
from src.jobs.runner import enqueue_job
from src.models import ProviderJob
from src.nba_analytics import stats_writers as writers
from src.providers.base import ProviderThrottled
from src.providers.stats_nba import endpoints

PROVIDER = "nba_stats"
SPORT = "nba"
JOB_SEASON = "nba_stats_season"
JOB_TEAM_UNIT = "nba_stats_team_unit"
JOB_IDENTITY = "nba_stats_identity"
JOB_CHECK = "nba_stats_check"
CHECK_PARTITION = "check:all"
# One attempt per run (like Sportradar): retrying a block would only dig the hole deeper. Retries
# live in the client's pacing and breaker; an admin retry resumes at the stored cursor.
NBA_STATS_MAX_ATTEMPTS = 1
# A 429 means "slow down", not failure: defer without consuming an attempt.
THROTTLE_RETRY_SECONDS = 30
# Handler-owned cursor entries carried from one unit of a job to the next.
REPORT_KEYS = ("season_report", "team_report", "identity_report", "check_report")
# A unit that succeeded this recently is not queued again by the daily check.
REFRESH_AFTER = timedelta(hours=20)
# A player whose identity lookup succeeded this recently is not looked up again (the lookup is one
# polite request each; a player still unlinked a week later is retried).
IDENTITY_RETRY_AFTER = timedelta(days=7)

SEASON_ENDPOINTS = ("leaguedashteamstats", "leaguedashplayerstats")
TEAM_ENDPOINTS = ("leaguedashlineups", "teamplayeronoffdetails", "shotchartdetail")

_NBA = NBAParser()


# ------------------------------------------------------------------ cursor report helpers

def _add(into: dict, delta: dict) -> dict:
    for k, v in delta.items():
        if isinstance(v, dict):
            sub = into.get(k)
            into[k] = _add(sub if isinstance(sub, dict) else {}, v)
        else:
            into[k] = (into.get(k) if isinstance(into.get(k), (int, float)) else 0) + v
    return into


def merge_job_state(db: Session, job_id: int, key: str, delta: dict, unit: FetchedUnit) -> None:
    """Add `delta` (numeric, nested ok) into cursor_json[key]; every other key is preserved.

    The runner writes the next cursor before apply, so this reads that value on the same session
    and neither commits nor touches teams/team_index. The merged value is mirrored into
    unit.next_cursor so fetch can carry it to the next unit, whose cursor write would otherwise
    replace it. (Same contract as the Sportradar helper; copied so this package does not import
    another provider's module.)
    """
    raw = db.execute(select(ProviderJob.cursor_json).where(ProviderJob.id == job_id)).scalar_one_or_none()
    try:
        state = json.loads(raw) if raw else {}
    except ValueError:
        state = {}
    if not isinstance(state, dict):
        state = {}
    existing = state.get(key)
    state[key] = _add(existing if isinstance(existing, dict) else {}, delta)
    db.execute(update(ProviderJob).where(ProviderJob.id == job_id).values(cursor_json=json.dumps(state)))
    unit.next_cursor[key] = state[key]


# ------------------------------------------------------------------ enqueue helpers

def enqueue_or_rearm(db, job_type: str, partition: str, now: Optional[datetime] = None) -> bool:
    """Enqueue an nba_stats job, or re-queue this partition's exhausted failed row.

    nba_stats jobs get one attempt per run, and the shared runner counts a failed row as active,
    so an exhausted row would otherwise block every later enqueue of that partition for good. A
    new request (the daily check, a backfill) is a fresh run: the failed row goes back to queued
    with attempts reset and its cursor kept, so a per-team unit resumes where it stopped. Caller
    commits (in a job, the runner does).
    """
    now = now or datetime.utcnow()
    failed = db.execute(select(ProviderJob).where(
        ProviderJob.provider == PROVIDER, ProviderJob.job_type == job_type,
        ProviderJob.partition_key == partition, ProviderJob.status == "failed")).scalars().first()
    if failed is not None and (failed.attempts or 0) >= (failed.max_attempts or 0):
        result = db.execute(
            update(ProviderJob)
            .where(ProviderJob.id == failed.id, ProviderJob.status == "failed")
            .values(status="queued", attempts=0, max_attempts=NBA_STATS_MAX_ATTEMPTS, run_after=now,
                    last_error=None, lease_owner=None, lease_expires_at=None, finished_at=None,
                    updated_at=now)
            .execution_options(synchronize_session=False))
        if result.rowcount == 1:
            return True
    _, created = enqueue_job(db, PROVIDER, job_type, partition,
                             max_attempts=NBA_STATS_MAX_ATTEMPTS, now=now)
    return created


def succeeded_since(db, job_type: str, partition: str, since: Optional[datetime]) -> bool:
    stmt = select(ProviderJob.id).where(
        ProviderJob.provider == PROVIDER, ProviderJob.job_type == job_type,
        ProviderJob.partition_key == partition, ProviderJob.status == "succeeded")
    if since is not None:
        stmt = stmt.where(ProviderJob.finished_at >= since)
    return db.execute(stmt.limit(1)).first() is not None


def identity_partition(person_id) -> str:
    return f"identity:player:{person_id}"


def season_partition(label: int, season_type: str, endpoint: str) -> str:
    return f"season:{label}:{season_type}:{endpoint}"


def team_partition(label: int, season_type: str, endpoint: str) -> str:
    return f"season:{label}:{season_type}:{endpoint}:team:all"


def _parse(partition_key):
    """endpoints.parse_partition, accepting the cursor-driven `:team:all` spelling."""
    if isinstance(partition_key, str) and partition_key.endswith(":team:all"):
        return endpoints.parse_partition(f"{partition_key[:-len('all')]}0")  # validates the rest
    return endpoints.parse_partition(partition_key)


# ------------------------------------------------------------------ handlers

class _StatsHandler:
    provider = PROVIDER
    job_type = ""
    kind = ""  # the endpoints.Partition kind this job type accepts
    label = "Team"
    # Queue a follow-up job; plan 14 and tests may replace it. Never commits.
    enqueue_fn: Callable = staticmethod(enqueue_or_rearm)

    def _partition(self, ctx: JobContext):
        try:
            part = _parse(ctx.partition_key)
        except ValueError:
            raise ValueError(f"{self.job_type} does not accept this partition") from None
        if part.kind != self.kind:
            raise ValueError(f"{self.job_type} does not accept partition {ctx.partition_key!r}")
        return part

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        self._partition(ctx)
        try:
            batch = await ctx.fetch_provider("fetch_analytics", sport=SPORT,
                                             partition_key=ctx.partition_key, cursor=ctx.cursor)
        except ProviderThrottled as exc:
            raise BudgetRefused(retry_after_seconds=THROTTLE_RETRY_SECONDS, message=str(exc)) from None
        # Everything else (StatsNbaBlocked, timeouts, 5xx, ValueError drift) propagates on purpose:
        # the runner records it with health.record_failure, which is how a block becomes visible.
        await ctx.heartbeat()
        carried = {k: v for k, v in (ctx.cursor or {}).items() if k in REPORT_KEYS}
        return FetchedUnit(payload={"rows": list(batch.rows), "cursor_in": dict(ctx.cursor or {})},
                           next_cursor={**dict(batch.next_cursor or {}), **carried}, done=batch.done)

    def cursor_label(self, cursor) -> str:
        cursor = cursor if isinstance(cursor, dict) else {}
        teams, idx = cursor.get("teams"), cursor.get("team_index")
        if not isinstance(teams, list) or isinstance(idx, bool) or not isinstance(idx, int):
            return "Not started"
        return f"{self.label} {idx} of {len(teams)}"


class NbaStatsSeasonHandler(_StatsHandler):
    """Team and player season advanced stats for one season and type."""

    job_type, kind = JOB_SEASON, "season"

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        part = self._partition(ctx)
        now, rows = ctx.now(), unit.payload["rows"]
        if part.endpoint == "leaguedashteamstats":
            counts = writers.write_team_rows(db, rows, part.label, part.season_type, now, ctx.job_id)
        elif part.endpoint == "leaguedashplayerstats":
            def wanted(person_id: str) -> bool:
                # skip a player whose lookup already succeeded recently, so the cap is not wasted on them
                return not succeeded_since(db, JOB_IDENTITY, identity_partition(person_id),
                                           now - IDENTITY_RETRY_AFTER)

            counts = writers.write_player_rows(db, rows, part.label, part.season_type, now, ctx.job_id,
                                               identity_filter=wanted)
            requests = counts.get("identity_requests", [])
            queued = sum(1 for pid in requests if self.enqueue_fn(db, JOB_IDENTITY, identity_partition(pid), now))
            counts["identity_jobs_queued"] = queued
        else:
            raise ValueError(f"{self.job_type} does not accept endpoint {part.endpoint!r}")
        merge_job_state(db, ctx.job_id, "season_report", writers.numeric_counts(counts), unit)


class NbaStatsTeamUnitHandler(_StatsHandler):
    """Lineups, on/off and shots, one team per unit (the cursor loops the 30 teams)."""

    job_type, kind = JOB_TEAM_UNIT, "team_unit"

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        part = self._partition(ctx)
        now, rows = ctx.now(), unit.payload["rows"]
        label, st = part.label, part.season_type
        if part.endpoint == "leaguedashlineups":
            counts = writers.write_lineups(db, rows, label, st, now, ctx.job_id)
        elif part.endpoint == "teamplayeronoffdetails":
            counts = writers.write_onoff(db, rows, label, st, now, ctx.job_id)
        elif part.endpoint == "shotchartdetail":
            counts = writers.write_shots(db, rows, label, st, now, ctx.job_id)
            zones = writers.write_league_zones(db, rows, label, st, now, ctx.job_id)
            counts.update({f"zones_{k}": v for k, v in zones.items()})
        else:
            raise ValueError(f"{self.job_type} does not accept endpoint {part.endpoint!r}")
        merge_job_state(db, ctx.job_id, "team_report", writers.numeric_counts(counts), unit)


class NbaStatsIdentityHandler(_StatsHandler):
    """One commonplayerinfo lookup, linked by exact profile only."""

    job_type, kind, label = JOB_IDENTITY, "identity", "Player"

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        self._partition(ctx)
        result = writers.apply_identity(db, unit.payload["rows"], ctx.now())
        merge_job_state(db, ctx.job_id, "identity_report", result, unit)


def _no_postseason(_day) -> bool:
    return False


class NbaStatsCheckHandler:
    """Daily orchestrator: fetch does nothing on the network; apply queues the child jobs.

    `postseason_fn(date) -> bool` is a class attribute so plan 14 can install the real postseason
    window test; the default never enqueues postseason units. Completed past seasons are only
    enqueued by the backfill CLI (plan 14), never here.
    """

    provider = PROVIDER
    job_type = JOB_CHECK
    postseason_fn: Callable = staticmethod(_no_postseason)
    enqueue_fn: Callable = staticmethod(enqueue_or_rearm)

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        if ctx.partition_key != CHECK_PARTITION:
            raise ValueError(f"{self.job_type} does not accept partition {ctx.partition_key!r}")
        return FetchedUnit(payload={"rows": []}, next_cursor={}, done=True)

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        if not settings.nba_stats_enabled:
            return  # shipped default is off: queue nothing
        now = ctx.now()
        # US Eastern date approximated as UTC - 5h, like the Sportradar check (no tz database needed).
        today = (now - timedelta(hours=5)).date()
        label = _NBA.current_espn_year(today)
        types = ["REG"] + (["PST"] if self.postseason_fn(today) else [])
        queued = skipped = 0
        for st in types:
            children = [(JOB_SEASON, season_partition(label, st, ep)) for ep in SEASON_ENDPOINTS]
            children += [(JOB_TEAM_UNIT, team_partition(label, st, ep)) for ep in TEAM_ENDPOINTS]
            for job_type, partition in children:
                if succeeded_since(db, job_type, partition, now - REFRESH_AFTER):
                    skipped += 1
                elif self.enqueue_fn(db, job_type, partition, now):
                    queued += 1
        merge_job_state(db, ctx.job_id, "check_report",
                        {"queued": queued, "skipped_recent": skipped, "runs": 1}, unit)


HANDLERS = (NbaStatsSeasonHandler, NbaStatsTeamUnitHandler, NbaStatsIdentityHandler, NbaStatsCheckHandler)


def register_stats_handlers() -> None:
    """Register each handler once; calling it again is a no-op."""
    for cls in HANDLERS:
        if get_handler(PROVIDER, cls.job_type) is None:
            register_handler(cls())
