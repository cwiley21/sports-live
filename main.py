from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Query, Request, Depends, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, model_validator
from typing import Any, Literal, Optional
from sse_starlette.sse import EventSourceResponse
from cachetools import TTLCache
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import asyncio
import inspect
import json
import copy
import logging
from datetime import date, datetime, timezone, timedelta
import src.data.nfl as data
import src.data.nba as nba_data
import src.data.mlb as mlb_data
from src.data import live_gateway
from src.providers.base import CapabilityUnavailable
from src.data import odds as odds_data
from src.data.features import fetch_team_form, fetch_team_roster_summary, build_matchup_payload
from src.llm.advice import get_advice, generate_legacy_advice, resolve_provider
from src.config import settings
from src.core import sgp
from src.core import live_odds
from src.data import live_quotes
from src.core.upstream import http_pool
import httpx
from src.core.resilience import CircuitBreakerOpenError, redact_secrets
from src.data.schemas_espn import ESPNDataError
from src.core.text_limits import COLUMN_LIMITS, clip
from src.core.streams import SharedStreams
from src.core.database import init_db, get_db
from src.core.odds_history import record_game_odds_snapshot, record_prop_snapshots
from src.core.auth import AuthCallbackError, oauth, get_oauth_providers, handle_oauth_callback, public_display_name
from src.core.token import verify_token
from src.core.roles import effective_roles, require_role
from src.api.admin.deps import admin_csrf_header
from src.core.identity import (  # noqa: F401
    get_or_create_dev_user, resolve_request_user, get_optional_user, get_session, token_from_request,
)
from src.core.session_cookie import (
    set_auth_cookie, clear_auth_cookie, SLIDING_REISSUE_AFTER, MAX_SESSION_AGE,
)
from src.core.token import create_access_token
from urllib.parse import urlsplit
from src.utils.validation import validate_game_id_or_raise, validate_team_name_or_raise
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, selectinload

# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------
scheduler = AsyncIOScheduler()


def _gated(fn, job_id: str):
    """Leader-gate a scheduled job so only the lease holder runs it (same job id => same OS lock)."""
    from src.jobs.leader import leader_gated
    return leader_gated(fn, job_id=job_id)


def _leader_job(job_id: str):
    return lambda fn: _gated(fn, job_id)


def _ungated(fn):
    """Direct (manual) callers bypass the lease: unwrap a leader-gated job if it is one."""
    return getattr(fn, "__wrapped__", fn)


async def _purge_expired_advice_cache():
    """Remove expired LLM advice cache rows (runs hourly)."""
    from src.core.database import SessionLocal
    from src.models import LLMAdviceCache
    db = SessionLocal()
    try:
        now = datetime.utcnow()
        db.query(LLMAdviceCache).filter(LLMAdviceCache.expires_at < now).delete()
        db.commit()
    finally:
        db.close()


async def _sgp_ingest_fn(db, sport: str, espn_id: str) -> None:
    """Inline box-score ingest hook for SGP resolution. Never raises."""
    if not settings.ingest_jobs_enabled:
        return
    try:
        from src.ingest.espn_client import EspnIngestClient
        from src.ingest.ingest import ingest_game
        async with EspnIngestClient() as client:
            # Gather the network results first so ingest_game's DB transaction (opened by
            # its first SELECT) is never idle across a slow ESPN response.
            summary = await client.get_summary(sport, espn_id)
            await client.league_team_ids(sport)  # warm the module-level cache
            await ingest_game(db, client, sport, espn_id, summary=summary)
    except Exception:
        logger.warning("SGP inline ingest failed for %s %s", sport, espn_id, exc_info=True)


@_leader_job("resolve_sgp_predictions")
async def _run_sgp_resolution() -> int:
    from src.core.database import SessionLocal
    from src.core.sgp_resolution import resolve_sgp_predictions
    return await resolve_sgp_predictions(
        SessionLocal, settle_fn=_settle_into_bankroll, ingest_fn=_sgp_ingest_fn
    )


SGP_JOB_OPTIONS = dict(minutes=15, id="resolve_sgp_predictions", max_instances=1, coalesce=True,
                       replace_existing=True)


def _register_sgp_job(sched) -> None:
    sched.add_job(_run_sgp_resolution, "interval", **SGP_JOB_OPTIONS)


async def _parlay_fetch_game(sport: str, game_id: str):
    """Fresh ESPN game summary for parlay resolution. Returns None on any failure."""
    try:
        source = SPORT_DATA.get(sport)
        if source is None:
            logger.error("Unknown sport %r in parlay resolution", sport)
            return None
        return await source.get_game_summary(game_id, require_fresh=True)
    except Exception as exc:
        logger.warning("parlay resolution: fresh data unavailable for %s %s: %s", sport, game_id, exc)
        return None


@_leader_job("resolve_parlay_predictions")
async def _run_parlay_resolution() -> int:
    from src.core.database import SessionLocal
    from src.core.parlay_resolution import resolve_parlay_predictions
    return await resolve_parlay_predictions(
        SessionLocal, fetch_game_fn=_parlay_fetch_game, settle_fn=_settle_into_bankroll
    )


PARLAY_JOB_OPTIONS = dict(minutes=15, id="resolve_parlay_predictions", max_instances=1,
                          coalesce=True, replace_existing=True)


def _register_parlay_job(sched) -> None:
    sched.add_job(_run_parlay_resolution, "interval", **PARLAY_JOB_OPTIONS)


PROVIDER_RUNNER_JOB_OPTIONS = dict(seconds=settings.provider_job_tick_seconds, id="run_provider_jobs",
                                   max_instances=1, coalesce=True, replace_existing=True)


async def _run_provider_jobs() -> int:
    """One provider-runner tick. Imports are local to avoid import cycles."""
    from src.core.database import SessionLocal
    from src.jobs.budget import make_budget_resolver
    from src.jobs.partitions import LAB_JOB_TYPES
    from src.jobs.runner import run_provider_jobs_once
    return await run_provider_jobs_once(SessionLocal, budget_resolver=make_budget_resolver(SessionLocal),
                                        exclude_job_types=LAB_JOB_TYPES)


_run_provider_jobs = _gated(_run_provider_jobs, "run_provider_jobs")


def _close_orphaned_lab_rows() -> dict:
    """SRV-CR-03: close lab_runs / lab_exports rows whose job was reaped or failed, so they free the owner's slots."""
    from src.core.database import SessionLocal
    from src.lab.jobs import close_orphaned_lab_rows
    with SessionLocal() as db:
        return close_orphaned_lab_rows(db)


async def _run_lab_jobs() -> int:
    """One Lab-runner tick: claims only Lab job types so a long backtest never delays provider delivery.

    The claim reaps expired Lab jobs first; the tick then closes the Lab rows those jobs left open.
    """
    from src.core.database import SessionLocal
    from src.jobs.partitions import LAB_JOB_TYPES
    from src.jobs.runner import run_provider_jobs_once
    try:
        return await run_provider_jobs_once(SessionLocal, max_jobs=1, job_types=LAB_JOB_TYPES)
    finally:
        try:
            await asyncio.to_thread(_close_orphaned_lab_rows)
        except Exception:
            logger.warning("closing orphaned lab rows failed", exc_info=True)


_run_lab_jobs = _gated(_run_lab_jobs, "lab_job_runner")


def _register_provider_runner_job(sched) -> None:
    if not settings.provider_runner_enabled:
        return
    options = dict(PROVIDER_RUNNER_JOB_OPTIONS, seconds=settings.provider_job_tick_seconds)
    sched.add_job(_run_provider_jobs, "interval", **options)


def _register_lab_runner_job(sched) -> None:
    """The Lab tick has its own switch (SRV-WR-06): turning the provider runner off must not strand Lab jobs."""
    if not settings.lab_runner_enabled:
        return
    options = dict(PROVIDER_RUNNER_JOB_OPTIONS, seconds=settings.provider_job_tick_seconds, id="lab_job_runner")
    sched.add_job(_run_lab_jobs, "interval", **options)


def _load_provider_layer() -> None:
    """Discover providers, metrics and the generic job handlers. Never stops startup."""
    try:
        from src.analytics import registry as analytics_registry
        from src.providers import registry as provider_registry
        from src.lab import jobs as lab_jobs
        from src.nflverse import jobs as nflverse_jobs
        from src.sportradar import scheduling as sportradar_scheduling
        from src.settlement import mismatch
        provider_registry.ensure_loaded()
        analytics_registry.ensure_loaded()
        mismatch.register()
        nflverse_jobs.register()
        lab_jobs.register()  # lab_backtest handler (Phase 15)
        sportradar_scheduling.register()
        # --- Phase 14: NBA analytics (handlers only; registering queues and calls nothing) ---
        from src.nba_analytics import scheduling as nba_scheduling
        nba_scheduling.register()
    except Exception:
        logger.warning("provider layer failed to load", exc_info=True)


NFLVERSE_CHECK_JOB_OPTIONS = dict(hour=18, minute=30, timezone="UTC", id="nflverse_check",
                                  max_instances=1, coalesce=True, replace_existing=True)


def _enqueue_nflverse_check() -> bool:
    """Daily poll: queue one check job (a no-op while nflverse_enabled is false)."""
    from src.core.database import SessionLocal
    from src.nflverse.jobs import enqueue_nflverse_check
    return enqueue_nflverse_check(SessionLocal)


# A start-up delay for catch-up runs: the scheduler lease and the provider layer are in place by then.
STARTUP_RUN_DELAY = timedelta(minutes=2)
# The daily check is a fixed-time cron; it never fires for a day the process was down at 18:30 UTC (or
# restarted across it), and NFL analytics turn stale after `nflverse_stale_after_days`. Catch up at start.
NFLVERSE_CATCH_UP_AFTER = timedelta(hours=24)


def _startup_run_time(now: Optional[datetime] = None) -> datetime:
    return (now or datetime.now(timezone.utc)) + STARTUP_RUN_DELAY


def _nflverse_catch_up(session_factory=None, now: Optional[datetime] = None) -> bool:
    """Start-up: queue a check when the last successful daily check is older than a day (or never ran)."""
    if not settings.nflverse_enabled:
        return False
    from src.models import ProviderHealth
    from src.nflverse.jobs import CHECK_JOB, PROVIDER, enqueue_nflverse_check
    if session_factory is None:
        from src.core.database import SessionLocal as session_factory
    now = now or datetime.now(timezone.utc)
    with session_factory() as db:
        health = db.get(ProviderHealth, (PROVIDER, CHECK_JOB))
        last = health.last_success_at if health is not None else None
    if last is not None:
        last = last if last.tzinfo is not None else last.replace(tzinfo=timezone.utc)
        if now - last <= NFLVERSE_CATCH_UP_AFTER:
            return False
    return enqueue_nflverse_check(session_factory, now=now)


SPORTRADAR_CHECK_JOB_OPTIONS = dict(hour=18, minute=30, timezone="UTC", id="sportradar_check",
                                    max_instances=1, coalesce=True, replace_existing=True)


def _enqueue_sportradar_check() -> bool:
    """Daily poll: queue one check job (a no-op unless sportradar is enabled and keyed)."""
    from src.core.database import SessionLocal
    from src.sportradar.scheduling import enqueue_sportradar_check
    return enqueue_sportradar_check(SessionLocal)


# --- Phase 14: NBA analytics: daily jobs (every one is OFF by default) ---
# A job is added to the scheduler only when its own setting is on (restart to change it), and the
# enqueue helpers re-check the setting before they open a session. Off-peak, UTC.
#   nba_stats_check  -> NBA_STATS_ENABLED          stats.nba.com daily check (network, via the runner)
#   nba_derive       -> NBA_DERIVE_ENABLED         local derive job (no network)
#                    -> NBA_BIO_BACKFILL_ENABLED   ESPN bio backfill (network, 25 players a run)
NBA_STATS_CHECK_JOB_OPTIONS = dict(hour=9, minute=15, timezone="UTC", id="nba_stats_check",
                                   max_instances=1, coalesce=True, replace_existing=True)
NBA_DERIVE_JOB_OPTIONS = dict(hour=10, minute=30, timezone="UTC", id="nba_derive",
                              max_instances=1, coalesce=True, replace_existing=True)


def _enqueue_nba_stats_check():
    """Daily poll: queue one nba_stats_check job (None while nba_stats_enabled is false or paused)."""
    from src.core.database import SessionLocal
    from src.nba_analytics.scheduling import enqueue_nba_stats_check
    return enqueue_nba_stats_check(SessionLocal)


def _enqueue_nba_derive():
    """Daily: queue the derive and/or bio job, each behind its own setting (None when both are off)."""
    from src.core.database import SessionLocal
    from src.nba_analytics.scheduling import enqueue_nba_derive
    return enqueue_nba_derive(SessionLocal)


def _register_nba_jobs(sched) -> None:
    if settings.nba_stats_enabled:
        sched.add_job(_gated(_enqueue_nba_stats_check, "nba_stats_check"), "cron", **NBA_STATS_CHECK_JOB_OPTIONS)
    if settings.nba_derive_enabled or settings.nba_bio_backfill_enabled:
        sched.add_job(_gated(_enqueue_nba_derive, "nba_derive"), "cron", **NBA_DERIVE_JOB_OPTIONS)


# --- Phase 31 (ID-04): nflverse ESPN-id seed, OFF by default (production DB writes are owner-gated) ---
ID_MAP_SEED_JOB_OPTIONS = dict(hour=9, minute=15, timezone="UTC", id="id_map_seed",
                               max_instances=1, coalesce=True, replace_existing=True)
ID_MAP_WEEK_CHECK_JOB_OPTIONS = dict(minutes=30, id="id_map_week_check",
                                     max_instances=1, coalesce=True, replace_existing=True)


def _enqueue_id_map_seed():
    """Daily seed of the current and next NFL week (no-op while id_map_seed_enabled is false)."""
    if not settings.id_map_seed_enabled:
        return None
    from datetime import datetime
    from src.core.database import SessionLocal
    from src.linking.seed import seed_nfl_weeks
    db = SessionLocal()
    try:
        result = seed_nfl_weeks(db, datetime.utcnow())
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _id_map_week_check():
    """Every 30 minutes: reseed only when the current NFL week changed since the last seed."""
    if not settings.id_map_seed_enabled:
        return None
    from datetime import datetime
    from src.core.database import SessionLocal
    from src.linking.seed import week_changed_run
    db = SessionLocal()
    try:
        # The commit runs inside week_changed_run, before the week is recorded as seeded.
        return week_changed_run(db, datetime.utcnow(), commit=db.commit)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _register_id_map_jobs(sched) -> None:
    if settings.id_map_seed_enabled:
        sched.add_job(_gated(_enqueue_id_map_seed, "id_map_seed"), "cron", **ID_MAP_SEED_JOB_OPTIONS)
        sched.add_job(_gated(_id_map_week_check, "id_map_week_check"), "interval",
                      **ID_MAP_WEEK_CHECK_JOB_OPTIONS)


LAB_JOB_OPTIONS = dict(max_instances=1, coalesce=True, replace_existing=True)


async def _run_lab_prop_snapshot() -> dict:
    """15.1-17: capture player-prop lines at open, T-24h, T-2h and closing (NFL then NBA)."""
    from src.core.database import SessionLocal
    from src.lab.snapshots import snapshot_player_props

    now = datetime.now(timezone.utc)
    return {sport: await snapshot_player_props(SessionLocal, _fetch_game_props_for_snapshot, now, sport=sport)
            for sport in ("nfl", "nba")}


async def _run_lab_odds_snapshot() -> dict:
    """Phase 15: snapshot NFL odds into game_odds_history on a schedule (no user traffic needed)."""
    from src.core.database import SessionLocal
    from src.lab.snapshots import snapshot_nfl_odds
    return await snapshot_nfl_odds(SessionLocal, odds_data.fetch_game_odds,
                                   datetime.now(timezone.utc))


def _run_lab_status_snapshot() -> int:
    """Phase 15: snapshot PlayerStatus at T-24h and T-3h before each upcoming NFL game."""
    from src.core.database import SessionLocal
    from src.lab.snapshots import snapshot_player_status
    return snapshot_player_status(SessionLocal, datetime.now(timezone.utc))


async def _run_lab_weather_capture() -> dict:
    """Phase 15: store Open-Meteo forecasts for upcoming outdoor NFL games at T-24h and T-3h."""
    from src.core.database import SessionLocal
    from src.core.upstream import upstream_client
    from src.lab.weather import capture_weather, fetch_forecast

    async with upstream_client(timeout=settings.lab_weather_timeout_seconds,
                               provider="open_meteo") as client:
        async def fetch(venue, kickoff_utc):
            return await fetch_forecast(client, venue.lat, venue.lon, kickoff_utc,
                                        label=venue.stadium_id)

        return await capture_weather(SessionLocal, fetch, datetime.now(timezone.utc))


async def _run_lab_ratings_refresh() -> dict:
    """Phase 15: refit stored opponent-adjusted ratings for weeks with a game in the next 8 days."""
    from src.core.database import SessionLocal
    from src.lab.ratings.store import refresh_current_ratings
    return await refresh_current_ratings(SessionLocal, datetime.now(timezone.utc))


async def _run_lab_nba_ratings_refresh() -> dict:
    """Phase 15.1: refit stored NBA opponent-adjusted ratings for the current and the next weekly block."""
    from src.core.database import SessionLocal
    from src.lab.nba.ratings import refresh_nba_ratings
    return await refresh_nba_ratings(SessionLocal, datetime.now(timezone.utc))


async def _run_lab_live_writer() -> dict:
    """Phase 15: write insert-only live predictions for games kicking off within 60 minutes (decision 1 = B).

    The writer reads, ends its transaction, computes in a worker thread with its own Session, then inserts.
    """
    from src.core.database import SessionLocal
    from src.lab.live import run_live_writer
    return await run_live_writer(SessionLocal, datetime.now(timezone.utc))


def _run_lab_live_grader() -> dict:
    """Phase 15: insert a grade for every live prediction whose game has finished (insert-only table)."""
    from src.core.database import SessionLocal
    from src.lab import publish as publishing
    from src.lab.live import grade_live_predictions
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        counts = dict(grade_live_predictions(db, now))
        # 15.1-01: a provisional publication whose live interval turned entirely below zero leaves the public page
        counts["retired_provisional"] = int(publishing.enforce_interval_rule(db, now)["retired"])
        return counts
    finally:
        db.close()


async def _run_lab_nba_live_writer() -> dict:
    """Phase 15.1: write insert-only NBA live predictions for games tipping off within 60 minutes."""
    from src.core.database import SessionLocal
    from src.lab.nba.live import run_nba_live_writer
    return await run_nba_live_writer(SessionLocal, datetime.now(timezone.utc))


def _run_lab_nba_live_grader() -> dict:
    """Phase 15.1: insert a grade for every NBA live prediction whose game has finished (insert-only table)."""
    from src.core.database import SessionLocal
    from src.lab.nba.live import grade_nba_live_predictions
    db = SessionLocal()
    try:
        return dict(grade_nba_live_predictions(db, datetime.now(timezone.utc)))
    finally:
        db.close()


async def _run_lab_value_live_writer() -> dict:
    """Phase 15.1 plan 24: typed (margin, total, player stat) live predictions, NFL then NBA, merged counts."""
    from src.core.database import SessionLocal
    from src.lab.live_values import run_live_value_writer
    return await run_live_value_writer(SessionLocal, datetime.now(timezone.utc))


async def _run_lab_value_live_grader() -> dict:
    """Phase 15.1 plan 24: grade typed live predictions whose result is in, NFL then NBA, merged counts."""
    from src.core.database import SessionLocal
    from src.lab.live_values import run_live_value_grader
    return await run_live_value_grader(SessionLocal, datetime.now(timezone.utc))


def _run_lab_export_cleanup() -> dict:
    """Phase 15.1 plan 22: delete expired export files and orphaned temp files (idempotent)."""
    from src.core.database import SessionLocal
    from src.lab import exports as lab_exports
    return lab_exports.cleanup_expired(SessionLocal)


def _register_lab_jobs(sched) -> None:
    """Leader-gated like every scheduled job: 13.1's advisory lock keeps two workers from both running one."""
    if settings.lab_odds_snapshot_enabled:
        sched.add_job(_gated(_run_lab_odds_snapshot, "lab_odds_snapshot"), "interval", minutes=30,
                      id="lab_odds_snapshot", **LAB_JOB_OPTIONS)
    if settings.lab_prop_snapshot_enabled:
        sched.add_job(_gated(_run_lab_prop_snapshot, "lab_prop_snapshot"), "interval", minutes=15,
                      id="lab_prop_snapshot", **LAB_JOB_OPTIONS)
    sched.add_job(_gated(_run_lab_status_snapshot, "lab_status_snapshot"), "interval", minutes=5,
                  id="lab_status_snapshot", **LAB_JOB_OPTIONS)
    sched.add_job(_gated(_run_lab_export_cleanup, "lab_export_cleanup"), "interval", hours=1,
                  id="lab_export_cleanup", **LAB_JOB_OPTIONS)
    if settings.lab_weather_enabled:
        sched.add_job(_gated(_run_lab_weather_capture, "lab_weather_capture"), "interval", minutes=15,
                      id="lab_weather_capture", **LAB_JOB_OPTIONS)
    # The ratings refreshes run every few hours; an interval trigger's first run would otherwise wait a full
    # interval after every start or deploy, leaving outlooks empty that long. Run them once shortly after start.
    if settings.lab_ratings_enabled:
        sched.add_job(_gated(_run_lab_ratings_refresh, "lab_ratings_refresh"), "interval",
                      hours=settings.lab_ratings_refresh_hours, id="lab_ratings_refresh",
                      next_run_time=_startup_run_time(), **LAB_JOB_OPTIONS)
    if settings.lab_nba_ratings_enabled:
        sched.add_job(_gated(_run_lab_nba_ratings_refresh, "lab_nba_ratings_refresh"), "interval",
                      hours=settings.lab_nba_ratings_refresh_hours, id="lab_nba_ratings_refresh",
                      next_run_time=_startup_run_time(), **LAB_JOB_OPTIONS)
    if settings.lab_live_enabled:
        sched.add_job(_gated(_run_lab_live_writer, "lab_live_writer"), "interval",
                      minutes=settings.lab_live_interval_minutes, id="lab_live_writer", **LAB_JOB_OPTIONS)
        sched.add_job(_gated(_run_lab_live_grader, "lab_live_grader"), "interval", minutes=15,
                      id="lab_live_grader", **LAB_JOB_OPTIONS)
        if settings.lab_nba_live_enabled:
            sched.add_job(_gated(_run_lab_nba_live_writer, "lab_nba_live_writer"), "interval",
                          minutes=settings.lab_live_interval_minutes, id="lab_nba_live_writer", **LAB_JOB_OPTIONS)
            sched.add_job(_gated(_run_lab_nba_live_grader, "lab_nba_live_grader"), "interval", minutes=15,
                          id="lab_nba_live_grader", **LAB_JOB_OPTIONS)
        sched.add_job(_gated(_run_lab_value_live_writer, "lab_value_live_writer"), "interval", minutes=10,
                      id="lab_value_live_writer", **LAB_JOB_OPTIONS)
        sched.add_job(_gated(_run_lab_value_live_grader, "lab_value_live_grader"), "interval", minutes=15,
                      id="lab_value_live_grader", **LAB_JOB_OPTIONS)


def _register_core_jobs(sched) -> None:
    sched.add_job(_gated(_purge_expired_advice_cache, "purge_advice_cache"), "interval", hours=1,
                  id="purge_advice_cache")
    sched.add_job(_gated(_resolve_predictions, "resolve_predictions"), "interval", minutes=15,
                  id="resolve_predictions")
    _register_sgp_job(sched)
    _register_parlay_job(sched)
    sched.add_job(_gated(_enqueue_nflverse_check, "nflverse_check"), "cron", **NFLVERSE_CHECK_JOB_OPTIONS)
    sched.add_job(_gated(_nflverse_catch_up, "nflverse_catch_up"), "date", run_date=_startup_run_time(),
                  id="nflverse_catch_up", max_instances=1, replace_existing=True)
    sched.add_job(_gated(_enqueue_sportradar_check, "sportradar_check"), "cron", **SPORTRADAR_CHECK_JOB_OPTIONS)
    # --- Phase 14: NBA analytics ---
    _register_nba_jobs(sched)
    _register_id_map_jobs(sched)
    _register_lab_jobs(sched)


def _register_lease_keep_alive(sched) -> None:
    """Keep the scheduler lease held between job ticks (the TTL is shorter than the intervals)."""
    from src.jobs.leader import register_keep_alive
    register_keep_alive(sched)


def _release_scheduler_lease(session_factory=None) -> None:
    try:
        from src.core.database import SessionLocal
        from src.jobs import leader
        leader.release(session_factory or SessionLocal)
    except Exception:
        logger.warning("scheduler lease release failed", exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    _load_provider_layer()
    _register_core_jobs(scheduler)
    _register_provider_runner_job(scheduler)
    _register_lab_runner_job(scheduler)
    _register_lease_keep_alive(scheduler)
    from src.config import settings as _settings
    if _settings.ingest_jobs_enabled:
        from src.ingest.live import register_ingest_jobs
        register_ingest_jobs(scheduler)
    scheduler.start()
    try:
        async with http_pool():
            try:
                yield
            finally:
                await stream_hub.close()
    finally:
        scheduler.shutdown(wait=False)
        _release_scheduler_lease()


app = FastAPI(
    title=settings.api_title,
    description="Live game tracking API using ESPN data",
    version=settings.api_version,
    lifespan=lifespan,
)

settings.validate_auth_config()

# SessionMiddleware (OAuth state) is added first so CORS stays the outermost wrapper.
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.get_session_secret(),
    same_site="lax",
    https_only=settings.environment != "development",
    max_age=600,
)


def _is_blocked_cookie_write(request: Request) -> bool:
    """True for a state-changing request carrying the auth cookie from an origin we don't allow.

    SameSite=Lax stops cross-site POSTs but not same-site ones (sibling subdomains, other ports on
    localhost), and a body with no Content-Type avoids a CORS preflight yet still parses as JSON.
    Requests with neither header are not from a browser, so no cookie was attached on their behalf.
    """
    if request.method in ("GET", "HEAD", "OPTIONS") or settings.auth_cookie_name not in request.cookies:
        return False
    if request.headers.get("authorization", "").lower().startswith("bearer "):
        return False  # identity comes from the header, which a browser never attaches on its own
    origin = request.headers.get("origin")
    if origin:
        if origin in settings.get_cors_origins():
            return False
        return urlsplit(origin).netloc != request.headers.get("host")  # own origin, e.g. /docs
    return request.headers.get("sec-fetch-site") not in (None, "same-origin", "none")


# Added before CORS so CORS stays outside it.
@app.middleware("http")
async def csrf_origin_check(request: Request, call_next):
    if _is_blocked_cookie_write(request):
        return JSONResponse(status_code=403, content={"error": "Cross-origin request blocked", "code": "CSRF"})
    return await call_next(request)


# CORS - environment-aware (explicit origin lists only: validate_auth_config refuses "*" at startup)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "X-Live-Source", "X-Live-Freshness", "X-Live-Unmapped"],  # the Lab exports download reads its file name from this header
)

# Initialize database
init_db()

# Caching with settings-based TTL
scoreboard_cache = TTLCache(maxsize=1, ttl=settings.cache_ttl_scoreboard)
game_cache = TTLCache(maxsize=50, ttl=settings.cache_ttl_game)
news_cache = TTLCache(maxsize=1, ttl=settings.cache_ttl_news)
nba_scoreboard_cache = TTLCache(maxsize=1, ttl=settings.cache_ttl_scoreboard)
nba_game_cache = TTLCache(maxsize=50, ttl=settings.cache_ttl_game)
nba_news_cache = TTLCache(maxsize=1, ttl=settings.cache_ttl_news)
mlb_scoreboard_cache = TTLCache(maxsize=1, ttl=settings.cache_ttl_scoreboard)
mlb_game_cache = TTLCache(maxsize=50, ttl=settings.cache_ttl_game)
mlb_news_cache = TTLCache(maxsize=1, ttl=settings.cache_ttl_news)

# Sport -> ESPN data module registry (single place to add a sport)
logger = logging.getLogger(__name__)

SPORT_DATA = {"nfl": data, "nba": nba_data, "mlb": mlb_data}


def _source_for(sport: str):
    try:
        return SPORT_DATA[sport]
    except KeyError:
        raise HTTPException(status_code=400, detail=f"Unsupported sport: {sport}")


def _require_development() -> None:
    """Gate for dev-only routes: 403 unless ENVIRONMENT=development.

    Guards ONLY the POST .../props line-replacement routes (those lines are what SGP picks
    snapshot; production line rewrites by an admin are deliberately NOT enabled, Phase 11 Q1).
    The manual settlement trigger moved to the admin role in all environments (11-19).
    """
    if settings.environment != "development":
        raise HTTPException(status_code=403, detail="This route is only available in development")


def _require_signed_in(request: Request, db: Session = Depends(get_db)) -> None:
    """Gate for the /refresh routes: 401 unless signed in. They can spend Odds API quota."""
    resolve_request_user(db, request)


class APIError(BaseModel):
    error: str
    code: str


def extract_token(request: Request, token_cookie: Optional[str]) -> Optional[str]:
    """Extract auth token from Authorization header or cookies."""
    auth_header = request.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    if token_cookie:
        return token_cookie
    cookie_token = request.cookies.get("access_token") or request.cookies.get("token")
    if cookie_token:
        return cookie_token
    return None




MIN_PICKS_PER_WEEK = 1


def _current_week_season(as_of: Optional[datetime] = None) -> tuple[int, int]:
    """Return (iso_week, iso_year) for the bankroll ledger, independent of ESPN's NFL/NBA
    week numbering. The ISO calendar week keeps the allotment cadence uniform across sports."""
    moment = as_of or datetime.utcnow()
    iso_year, iso_week, _ = moment.isocalendar()
    return iso_week, iso_year


SHARED_BANKROLL = "all"


def get_or_create_bankroll(db: Session, user, as_of: Optional[datetime] = None, *,
                           commit: bool = True):
    """Get (or create) the shared bankroll row for the ISO week containing `as_of` (default now).

    Carry-forward: a new week's running_balance equals the most recent EARLIER week's
    current_balance for this user (0 if none; bounded by the requested week).
    current_balance = running_balance + allotment.

    commit=False only flushes a new row, so a caller mid-transaction (settlement) keeps its
    claim, points and bankroll change in one commit.
    """
    from sqlalchemy import or_, and_
    from src.models import BettingBankroll

    week, season = _current_week_season(as_of)
    bankroll = db.query(BettingBankroll).filter(
        BettingBankroll.user_id == user.id,
        BettingBankroll.sport == SHARED_BANKROLL,
        BettingBankroll.week == week,
        BettingBankroll.season == season,
    ).first()
    if bankroll:
        return bankroll

    previous = db.query(BettingBankroll).filter(
        BettingBankroll.user_id == user.id,
        BettingBankroll.sport == SHARED_BANKROLL,
        or_(
            BettingBankroll.season < season,
            and_(BettingBankroll.season == season, BettingBankroll.week < week),
        ),
    ).order_by(BettingBankroll.season.desc(), BettingBankroll.week.desc()).first()

    weekly_allotment = 1000
    running_balance = previous.current_balance if previous else 0

    bankroll = BettingBankroll(
        user_id=user.id,
        sport=SHARED_BANKROLL,
        week=week,
        season=season,
        weekly_allotment=weekly_allotment,
        running_balance=running_balance,
        current_balance=running_balance + weekly_allotment,
        picks_made=0,
    )
    db.add(bankroll)
    if commit:
        db.commit()
        db.refresh(bankroll)
    else:
        db.flush()
    return bankroll


def _settle_into_bankroll(db: Session, owner, pred) -> None:
    """Apply pred.points_awarded to the pick's placed-week bankroll row AND every later week."""
    from src.models import BettingBankroll

    # Flush only: the caller commits the claim, points and bankroll change together (MD-01).
    placed = get_or_create_bankroll(db, owner, as_of=pred.created_at, commit=False)
    rows = db.query(BettingBankroll).filter(
        BettingBankroll.user_id == owner.id,
        BettingBankroll.sport == SHARED_BANKROLL,
    ).all()
    for row in rows:
        if (row.season, row.week) >= (placed.season, placed.week):
            row.running_balance += pred.points_awarded
            row.current_balance = row.running_balance + row.weekly_allotment


def _assert_game_not_started(game: dict) -> None:
    """Reject pick creation once the game has kicked off (lock exactly at kickoff)."""
    game_start_time = game.get("startTime")
    if not game_start_time:
        return  # fail-open: no start time means we can't enforce the lock
    try:
        start_dt = datetime.fromisoformat(str(game_start_time).replace("Z", "+00:00"))
    except ValueError:
        return  # fail-open on parse error
    if start_dt.tzinfo:
        start_utc = start_dt.astimezone(timezone.utc).replace(tzinfo=None)
    else:
        start_utc = start_dt
    if datetime.now(timezone.utc).replace(tzinfo=None) >= start_utc:
        raise HTTPException(status_code=400, detail="Game has already started; picks cannot be made")


# Season types (ESPN) that cannot be picked, per sport. The frontend registry mirrors this.
PICK_EXCLUDED_SEASON_TYPES: dict[str, set[int]] = {"mlb": {1}}


def _assert_pickable(game: dict, sport: str) -> None:
    """Reject events that are not eligible for picks (MLB non-club events, spring training)."""
    if sport == "mlb" and game.get("isClubGame") is False:
        raise HTTPException(
            status_code=400,
            detail="This event is not an MLB club game and is not available for picks",
        )
    excluded = PICK_EXCLUDED_SEASON_TYPES.get(sport, set())
    if game.get("seasonType") in excluded:
        raise HTTPException(
            status_code=400,
            detail="Spring training games are not available for picks",
        )


def _live_error(status: int, code: str, message: str) -> HTTPException:
    """Structured live-betting refusal; the global handler returns it as error: {code, message}."""
    return HTTPException(status_code=status, detail={"code": code, "message": message})


_LIVE_MESSAGES = {
    "live_stale": "This live line is out of date. Refresh the odds to get the current line, then place again.",
    "live_off": "Betting is off for this market right now.",
    "live_unavailable": "Live odds unavailable right now. Refresh to try again.",
    "live_rate_limited": "Too many refreshes. Try again in a moment.",
    "pregame_closed": "This game has already started, so it is no longer a pregame pick.",
    "game_final": "This game has ended.",
}


def _live_refusal(status: int, code: str) -> HTTPException:
    return _live_error(status, code, _LIVE_MESSAGES[code])


def _game_phase(game: dict) -> str:
    """Pure: 'live' when status.state is 'in', 'final' for 'post', else 'pregame'. Never raises."""
    state = (game.get("status") or {}).get("state") if isinstance(game, dict) else None
    if state == "in":
        return "live"
    if state == "post":
        return "final"
    return "pregame"


def _live_kickoff_or_raise(game: dict) -> datetime:
    """Kickoff as naive UTC for a live path; live_unavailable when missing or unparseable."""
    kickoff = _as_naive_utc(game.get("startTime"))
    if kickoff is None:
        raise _live_refusal(400, "live_unavailable")
    return kickoff


def _live_now() -> datetime:
    """Naive UTC now (tests pin this)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _placement_guard(game: dict, prediction) -> None:
    """Pregame-path guard: an explicit non-live placement on a live or final game gets a
    structured code; no placement on a state-'in' game keeps the legacy string error."""
    phase = _game_phase(game)
    if prediction.placement is not None:
        if phase == "live":
            raise _live_refusal(400, "pregame_closed")
        if phase == "final":
            raise _live_refusal(400, "game_final")
    elif phase == "live":
        raise HTTPException(status_code=400, detail="Game has already started; picks cannot be made")


def _enforce_bankroll_or_raise(db: Session, user):
    """Block new wagers once the current-week balance is zero or negative.
    Does not escrow the wager; balance is only changed at resolution (Plan 04-04).
    Returns the bankroll so the caller can call _record_pick() after a successful create."""
    bankroll = get_or_create_bankroll(db, user)
    if bankroll.current_balance <= 0:
        raise HTTPException(
            status_code=400,
            detail="Insufficient Betting Points balance. Balance refreshes with next week's allotment.",
        )
    return bankroll


def _record_pick(db: Session, bankroll) -> None:
    """Increment picks_made after a prediction row was successfully created."""
    bankroll.picks_made += 1
    db.commit()


def _as_naive_utc(value) -> Optional[datetime]:
    """Normalize a datetime or ISO string to naive UTC (None if unparseable)."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if value.tzinfo:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _settle_fetched_prediction(db, pred_id: int, game: dict, now: datetime) -> bool:
    """Score one prediction against freshly fetched game data. Synchronous on purpose: it
    holds a DB transaction, so it must never await (the server kills sessions that sit
    idle in a transaction). Returns True when the pick was settled and committed."""
    from src.core.resolution import (
        determine_outcome, is_ready_to_resolve, is_void,
        is_tied_moneyline, is_mlb_final, is_suspension_void,
    )
    from src.models import Prediction, GameOdds, Game

    # Re-load: the network await happened with no transaction open, so the row may have
    # been settled by another runner in the meantime.
    pred = db.get(Prediction, pred_id)
    if pred is None or pred.is_correct is not None:
        return False
    start_time = _as_naive_utc(pred.game_start_time)
    if not start_time:
        return False

    status_state = (game.get("status") or {}).get("state")
    is_mlb = pred.sport == "mlb"
    void_after = (
        timedelta(hours=settings.mlb_suspended_void_after_hours)
        if is_mlb else timedelta(hours=24)
    )
    if is_void(status_state, start_time, now, void_after):
        return False  # leave unresolved; harmless no-op each cycle
    if is_mlb:
        game_row = db.query(Game).filter(Game.espn_id == pred.game_id).first()
        suspended = bool(game.get("wasSuspended")) or bool(
            getattr(game_row, "was_suspended", None)
        )
        if is_suspension_void(
            status_name=game.get("statusName"),
            was_suspended=suspended,
            state=status_state,
            scheduled_start=start_time,
            current_start=_as_naive_utc(game.get("startTime")),
            now=now,
            window=timedelta(hours=settings.mlb_suspended_void_after_hours),
        ):
            return False  # open inside the window, void past it: same NULL outcome
        if not is_mlb_final(game.get("statusName")):
            return False
    if not is_ready_to_resolve(status_state, start_time, now):
        return False

    home_team = game.get("homeTeam") or {}
    away_team = game.get("awayTeam") or {}
    odds_record = db.query(GameOdds).filter(
        GameOdds.game_id == pred.game_id,
        GameOdds.sport == pred.sport,
    ).first()

    home_score = home_team.get("score") or 0
    away_score = away_team.get("score") or 0
    if is_mlb and is_tied_moneyline(pred.prediction_type, home_score, away_score):
        return False  # tied (weather-called) game: moneyline is void

    # Prefer the line snapshotted at pick time; legacy picks (NULL) use current odds.
    line_spread = pred.line_spread if pred.line_spread is not None else (
        odds_record.spread if odds_record else None)
    line_total = pred.line_total if pred.line_total is not None else (
        odds_record.total if odds_record else None)

    outcome = determine_outcome(
        prediction_type=pred.prediction_type,
        pick=pred.pick,
        home_abbr=home_team.get("abbreviation") or "",
        away_abbr=away_team.get("abbreviation") or "",
        home_score=home_score,
        away_score=away_score,
        spread=line_spread,
        total=line_total,
    )

    # Atomic claim (Phase 11): only one concurrent runner may settle this pick. The
    # claim, the score and the bankroll change commit together below; a loser rolls
    # back without touching the bankroll.
    claimed = db.query(Prediction).filter(
        Prediction.id == pred.id, Prediction.is_correct.is_(None),
    ).update({"is_correct": outcome}, synchronize_session=False)
    if claimed != 1:
        db.rollback()
        return False

    wager = pred.wager_amount if pred.wager_amount is not None else 0.0
    multiplier = pred.payout_multiplier if pred.payout_multiplier is not None else 1.0
    pred.is_correct = outcome
    pred.points_awarded = int(round(wager * multiplier)) if outcome else -int(round(wager))

    owner = pred.users[0] if pred.users else None
    if owner:
        # Settle against the bankroll week the pick was PLACED in.
        _settle_into_bankroll(db, owner, pred)

    db.commit()
    return True


async def _resolve_predictions(session_factory=None, now: Optional[datetime] = None) -> int:
    """Score unresolved straight-pick predictions (moneyline/spread/over_under) whose games
    have finished, and settle the picking user's weekly bankroll. SGP and game-parlay
    predictions (prediction_type 'sgp' / 'parlay') are skipped; they settle elsewhere.

    Idempotent: only rows with is_correct IS NULL are considered, and the prediction score
    and bankroll change are committed together. Void (postponed/cancelled) games are left
    untouched (is_correct None, points 0, no bankroll change). Returns number resolved.

    MLB rules: settle only on STATUS_FINAL (never on state 'post' alone). A tied moneyline is
    void. Suspended/postponed/rescheduled games share a window of
    mlb_suspended_void_after_hours from the ORIGINAL first pitch: final inside it settles,
    otherwise the pick stays NULL (void). Spread/total settle on the line snapshotted at pick
    time (Prediction.line_spread/line_total), falling back to current GameOdds for legacy picks.

    Transactions are never held across the ESPN await: the engine sets a server-side
    idle_in_transaction_session_timeout, so the read transaction is ended before each
    fetch and each pick is settled in its own short transaction. A database error on one
    pick (e.g. a killed session) is rolled back and logged without aborting the job."""
    from src.core.database import SessionLocal
    from src.models import Prediction

    db = (session_factory or SessionLocal)()
    resolved = 0
    try:
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        unresolved = db.query(Prediction).filter(
            Prediction.is_correct.is_(None),
            Prediction.prediction_type.notin_(["sgp", "parlay"]),
        ).all()
        # Snapshot plain values so no ORM state is needed while the transaction is closed.
        candidates = [(p.id, p.sport, p.game_id, p.game_start_time) for p in unresolved]
        db.rollback()  # end the read transaction before any network await

        for pred_id, sport, game_id, game_start_time in candidates:
            start_time = _as_naive_utc(game_start_time)
            if not start_time:
                continue
            # Cheap pre-check: nothing can be final or void before the settle buffer elapses.
            if (now - start_time) < timedelta(hours=4):
                continue

            try:
                source = SPORT_DATA.get(sport)
                if source is None:
                    logger.error("Unknown sport %r on prediction %s; skipping", sport, pred_id)
                    continue
                db.rollback()  # no transaction may be open across the ESPN await
                game = await source.get_game_summary(game_id, require_fresh=True)
            except Exception as exc:  # fresh data unavailable: skip, retry next run
                print(f"resolve_predictions: skipping prediction {pred_id}: {exc}")
                continue
            if not game:
                continue

            try:
                if _settle_fetched_prediction(db, pred_id, game, now):
                    resolved += 1
            except OperationalError:
                logger.warning(
                    "resolve_predictions: database error on prediction %s; skipping",
                    pred_id, exc_info=True,
                )
            finally:
                # Settled or skipped, leave no transaction open for the next ESPN await.
                try:
                    db.rollback()
                except Exception:
                    logger.warning("resolve_predictions: rollback failed", exc_info=True)
    finally:
        db.close()
    return resolved


def _bankroll_response(db: Session, user) -> "BankrollResponse":
    bankroll = get_or_create_bankroll(db, user)
    return BankrollResponse(
        week=bankroll.week,
        season=bankroll.season,
        weekly_allotment=bankroll.weekly_allotment,
        running_balance=bankroll.running_balance,
        current_balance=bankroll.current_balance,
        picks_made=bankroll.picks_made,
        min_picks_per_week=MIN_PICKS_PER_WEEK,
        picks_remaining=max(0, MIN_PICKS_PER_WEEK - bankroll.picks_made),
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.detail, "code": f"HTTP_{exc.status_code}"},
        headers=getattr(exc, "headers", None),  # keep a route's private cache headers (SRV-WR-10)
    )


UPSTREAM_ERRORS = (CircuitBreakerOpenError, httpx.HTTPError, ESPNDataError, CapabilityUnavailable)


async def upstream_exception_handler(request: Request, exc: Exception):
    """An upstream data source (ESPN and the like) refused, failed or is tripped open, and there
    is no cached copy to serve. That is a 503 the client can retry, not a server bug."""
    logger.warning("upstream unavailable for %s: %s", request.url.path, redact_secrets(str(exc)))
    return JSONResponse(
        status_code=503,
        content={"error": "The live data source is unavailable right now.", "code": "UPSTREAM_UNAVAILABLE"},
        headers={"Retry-After": "60", "Cache-Control": "no-store"},
    )


for _exc in UPSTREAM_ERRORS:
    app.add_exception_handler(_exc, upstream_exception_handler)


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"error": redact_secrets(str(exc)), "code": "INTERNAL_ERROR"},
    )


# Auth Response Models
class AuthProvider(BaseModel):
    name: str
    enabled: bool


class CurrentUserResponse(BaseModel):
    user_id: int
    username: str
    email: str
    display_name: Optional[str]
    avatar_url: Optional[str]
    oauth_provider: Optional[str]
    roles: list[str] = []


class AuthProvidersResponse(BaseModel):
    providers: list[AuthProvider]


# Health check endpoint
@app.get("/health")
async def health_check():
    """Health check endpoint for deployment monitoring."""
    return {
        "status": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "environment": settings.environment,
    }


# Auth Endpoints
@app.get("/auth/providers", response_model=AuthProvidersResponse)
async def get_auth_providers():
    """Get list of OAuth providers (Apple is deferred, AUTH-02)."""
    configured = get_oauth_providers()
    return AuthProvidersResponse(
        providers=[AuthProvider(name=n, enabled=n in configured) for n in ("google", "github", "discord")]
    )


@app.get("/auth/login/{provider}")
async def login(provider: str, request: Request):
    """Initiate OAuth login flow for specified provider."""
    if provider not in get_oauth_providers():
        raise HTTPException(
            status_code=400,
            detail=f"OAuth provider '{provider}' is not configured"
        )
    
    redirect_uri = str(request.url_for("auth_callback", provider=provider))
    return await oauth.create_client(provider).authorize_redirect(request, redirect_uri)


@app.get("/auth/callback/{provider}")
async def auth_callback(
    provider: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """OAuth callback: sets the httpOnly session cookie and redirects (no token in the URL)."""
    try:
        result = await handle_oauth_callback(provider, request, db)
    except AuthCallbackError as e:
        return RedirectResponse(url=f"{settings.frontend_url}/login?error={e.code}", status_code=303)
    except HTTPException:
        return RedirectResponse(url=f"{settings.frontend_url}/login?error=oauth_failed", status_code=303)
    except Exception:
        logging.getLogger(__name__).exception("auth callback failed")
        return RedirectResponse(url=f"{settings.frontend_url}/login?error=oauth_failed", status_code=303)
    response = RedirectResponse(url=f"{settings.frontend_url}/auth/callback", status_code=303)
    set_auth_cookie(response, result["access_token"])
    return response


@app.post("/auth/logout")
async def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Revoke only the presented session, then clear the cookie."""
    raw = token_from_request(request)
    data = verify_token(raw) if raw else None
    if data is not None:
        session = get_session(db, data)
        if session is not None and session.revoked_at is None and str(session.user_id) == str(data.sub):
            session.revoked_at = datetime.utcnow()
            db.commit()
    clear_auth_cookie(response)
    response.delete_cookie("token", path="/")
    return {"message": "Logged out successfully"}


def _current_user_response(user, db: Session) -> CurrentUserResponse:
    return CurrentUserResponse(
        user_id=user.id,
        username=user.username,
        email=user.email,
        display_name=public_display_name(user),
        avatar_url=user.avatar_url,
        oauth_provider=user.oauth_provider,
        roles=effective_roles(db, user),
    )


@app.get("/auth/me", response_model=CurrentUserResponse)
async def get_current_user(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Current user; re-issues the cookie (same sid) once the token is 7+ days old."""
    user = get_optional_user(db, request)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")

    raw = token_from_request(request)
    data = verify_token(raw) if raw else None
    session = get_session(db, data) if data else None
    if data is not None and session is not None and data.iat is not None:
        now = datetime.now(timezone.utc)
        issued = datetime.fromtimestamp(data.iat, tz=timezone.utc)
        created = session.created_at or datetime.utcnow()
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if now - issued > SLIDING_REISSUE_AFTER and now - created < MAX_SESSION_AGE:
            from sqlalchemy import text
            res = db.execute(
                text("UPDATE auth_sessions SET last_reissued_at = :now "
                     "WHERE id = :sid AND revoked_at IS NULL"),
                {"now": datetime.utcnow(), "sid": session.id},
            )
            db.commit()
            if res.rowcount == 1:
                fresh = create_access_token(
                    user.id, user.email, user.oauth_provider, user.oauth_id, sid=session.id
                )
                set_auth_cookie(response, fresh)
    return _current_user_response(user, db)


class DisplayNameUpdate(BaseModel):
    display_name: str


@app.patch("/auth/me", response_model=CurrentUserResponse)
async def update_current_user(
    body: DisplayNameUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    """Update the signed-in user's display name (trimmed, 2-32 chars, no control chars)."""
    user = get_optional_user(db, request)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    name = body.display_name.strip()
    if not 2 <= len(name) <= 32:
        raise HTTPException(status_code=422, detail="Display name must be 2-32 characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise HTTPException(status_code=422, detail="Display name contains invalid characters")
    user.display_name = name
    db.commit()
    db.refresh(user)
    return _current_user_response(user, db)


# Single cache-header middleware (SSE paths are never cached)
@app.middleware("http")
async def add_cache_headers(request: Request, call_next):
    """Add Cache-Control headers based on endpoint."""
    response = await call_next(request)
    path = request.url.path
    no_cache = "no-cache, no-store, must-revalidate"

    # SSE: leave headers alone (sse-starlette sets no-store)
    if path.startswith("/stream") or path.endswith("/stream")             or "text/event-stream" in response.headers.get("content-type", ""):
        return response

    if request.method != "GET":
        return response

    # Server errors (an upstream 503 included) keep their own headers and are never made cacheable.
    if response.status_code >= 500:
        return response

    # Incomplete substitute (db/nflverse) answers keep the route's own no-store.
    if response.headers.get("Cache-Control") == "no-store"             and response.headers.get("X-Live-Source") in ("db", "nflverse"):
        return response

    # Kill switch on: a stale (saved-copy) live answer is never publicly cacheable.
    if settings.live_fallback_enabled and response.headers.get("X-Live-Freshness") == "stale":
        response.headers["Cache-Control"] = "no-store"
        return response

    # A partial answer (fallback games omitted for want of an ESPN id) is never cached.
    unmapped = response.headers.get("X-Live-Unmapped", "0")
    if unmapped.isdigit() and int(unmapped) > 0:
        response.headers["Cache-Control"] = "no-store"
        return response

    if path == "/health" or path in ("/bankroll", "/my-stats") or path.startswith("/my-")             or (path.startswith(("/games/", "/nba/games/", "/mlb/games/")) and path.endswith(("/predictions", "/odds", "/live-odds"))):
        response.headers["Cache-Control"] = no_cache
    elif path in ("/news", "/nba/news", "/mlb/news") or (path.startswith(("/games/", "/nba/games/", "/mlb/games/")) and path.endswith("/news")):
        response.headers["Cache-Control"] = f"public, max-age={settings.cache_ttl_news}"
    elif path.startswith(("/games", "/nba/games", "/mlb/games")):
        response.headers["Cache-Control"] = f"public, max-age={settings.cache_ttl_game}"
    elif path.startswith("/standings"):
        # Routes set their own (bracket uses live/final TTLs); only fill in when absent.
        if "cache-control" not in response.headers:
            response.headers["Cache-Control"] = f"public, max-age={settings.cache_ttl_standings}"

    return response


# Pydantic Models
class Team(BaseModel):
    id: Optional[str]
    name: Optional[str]
    abbreviation: Optional[str]
    score: int
    logo: Optional[str] = None
    logoDark: Optional[str] = None
    displayName: Optional[str] = None
    homeAway: Optional[str] = None
    record: Optional[str] = None
    color: Optional[str] = None
    alternateColor: Optional[str] = None
    linescores: Optional[list[int]] = None


class GameStatus(BaseModel):
    state: Optional[str]
    detail: Optional[str]
    description: Optional[str]
    period: int
    clock: str


class GameLine(BaseModel):
    details: Optional[str] = None
    overUnder: Optional[float] = None
    spread: Optional[float] = None
    provider: Optional[str] = None


class Situation(BaseModel):
    down: Optional[int] = None
    distance: Optional[int] = None
    yardLine: Optional[int] = None
    downDistanceText: Optional[str] = None
    possession: Optional[str] = None
    possessionTeam: Optional[str] = None
    isRedZone: bool = False
    lastPlay: Optional[str] = None


class TopPerformer(BaseModel):
    id: Optional[str] = None
    name: str
    shortName: Optional[str] = None
    teamId: Optional[str] = None
    teamAbbr: Optional[str] = None
    position: Optional[str] = None
    headshot: Optional[str] = None
    category: Optional[str] = None
    line: Optional[str] = None


class TopPerformers(BaseModel):
    scope: str  # "game" | "season"
    players: list[TopPerformer]


class Game(BaseModel):
    id: str
    name: Optional[str]
    shortName: Optional[str]
    homeTeam: Optional[Team]
    awayTeam: Optional[Team]
    status: GameStatus
    isLive: bool
    startTime: Optional[str]
    odds: Optional[GameLine] = None
    situation: Optional[Situation] = None
    seasonType: Optional[int] = None
    isClubGame: Optional[bool] = None
    topPerformers: Optional[TopPerformers] = None


class GamesResponse(BaseModel):
    games: list[Game]
    lastUpdated: str
    week: Optional[int]
    season: Optional[int]


class Drive(BaseModel):
    id: Optional[str] = None
    description: Optional[str]
    result: Optional[str] = None
    plays: int
    yards: int
    timeOfPossession: Optional[str]
    team: Optional[str]


class StatLeader(BaseModel):
    athlete_id: Optional[str] = None
    category: Optional[str]
    player: Optional[str]
    team: Optional[str]
    stat: Optional[str]
    headshot: Optional[str] = None
    position: Optional[str] = None
    jersey: Optional[str] = None


class ScoringPlay(BaseModel):
    period: Optional[int]
    clock: Optional[str]
    team: Optional[str]
    type: Optional[str]
    text: Optional[str]
    awayScore: Optional[int]
    homeScore: Optional[int]


class InjuryEntry(BaseModel):
    name: Optional[str] = None
    position: Optional[str] = None
    status: Optional[str] = None
    type: Optional[str] = None


class HomeAwayInjuries(BaseModel):
    home: list[InjuryEntry] = []
    away: list[InjuryEntry] = []


class LastFiveEntry(BaseModel):
    result: Optional[str] = None
    score: Optional[str] = None
    atVs: Optional[str] = None
    opponent: Optional[str] = None


class HomeAwayLastFive(BaseModel):
    home: list[LastFiveEntry] = []
    away: list[LastFiveEntry] = []


class TeamStatEntry(BaseModel):
    label: Optional[str] = None
    value: Optional[str] = None


class HomeAwayTeamStats(BaseModel):
    home: list[TeamStatEntry] = []
    away: list[TeamStatEntry] = []


class SeriesSide(BaseModel):
    abbreviation: Optional[str] = None
    score: Optional[int] = None
    winner: bool = False


class SeriesEvent(BaseModel):
    id: Optional[str] = None
    date: Optional[str] = None
    status: Optional[str] = None
    home: Optional[SeriesSide] = None
    away: Optional[SeriesSide] = None


class SeasonSeries(BaseModel):
    summary: Optional[str] = None
    events: list[SeriesEvent] = []


class GameDetail(BaseModel):
    id: str
    name: Optional[str] = None
    shortName: Optional[str] = None
    startTime: Optional[str] = None
    homeTeam: Optional[Team]
    awayTeam: Optional[Team]
    status: GameStatus
    situation: Optional[Situation] = None
    currentDrive: Optional[Drive] = None
    drives: list[Drive] = []
    leaders: list[StatLeader] = []
    scoringPlays: list[ScoringPlay] = []
    lastUpdated: str
    odds: Optional[GameLine] = None
    lastPlay: Optional[str] = None
    leadersLabel: Optional[str] = None
    injuries: Optional[HomeAwayInjuries] = None
    lastFive: Optional[HomeAwayLastFive] = None
    seasonSeries: Optional[SeasonSeries] = None
    teamStats: Optional[HomeAwayTeamStats] = None
    venue: Optional[str] = None
    seasonType: Optional[int] = None


class Play(BaseModel):
    id: Optional[str]
    text: Optional[str]
    clock: Optional[str]
    period: Optional[int]
    down: Optional[int] = None
    distance: Optional[int] = None
    yardLine: Optional[int] = None
    yardsGained: Optional[int] = None
    team: Optional[str]
    scoringPlay: bool


class PlaysResponse(BaseModel):
    gameId: str
    plays: list[Play]
    total: int
    limit: int
    offset: int
    lastUpdated: str


class BoxAthlete(BaseModel):
    name: Optional[str] = None
    position: Optional[str] = None
    jersey: Optional[str] = None
    headshot: Optional[str] = None
    id: Optional[str] = None
    stats: dict[str, Any] = {}


class BoxCategory(BaseModel):
    name: Optional[str] = None
    title: Optional[str] = None
    labels: list[str] = []
    totals: dict[str, Any] = {}
    athletes: list[BoxAthlete] = []


class BoxScoreTeam(BaseModel):
    team: Optional[str] = None
    categories: list[BoxCategory] = []
    teamStats: list[TeamStatEntry] = []


class BoxScoreResponse(BaseModel):
    gameId: str
    teams: list[BoxScoreTeam] = []
    homeTeam: BoxScoreTeam
    awayTeam: BoxScoreTeam
    lastUpdated: str


class NewsItem(BaseModel):
    headline: Optional[str]
    description: Optional[str]
    published: Optional[str]
    link: Optional[str]
    image: Optional[str]


class NewsResponse(BaseModel):
    articles: list[NewsItem]
    lastUpdated: str


# Predictions Models
class PredictionCreate(BaseModel):
    prediction_type: str  # "moneyline", "spread", "over_under"
    pick: str  # Team abbreviation or O/U
    confidence: float = 0.5  # 0.0 to 1.0
    wager_amount: Optional[float] = 100.0
    play_type: Optional[str] = None
    # The price the user was shown, checked against the current price like a parlay leg.
    # shown_line is for the picked side (the away spread is the negated home spread);
    # it is null for moneyline. shown_odds is required: a pick without one is refused.
    shown_line: Optional[float] = None
    shown_odds: Optional[int] = None
    # 'live' asks for a live straight pick priced from a fresh server-fetched line; absent or any
    # other value runs the pregame path.
    placement: Optional[str] = None


class SGPLegResponse(BaseModel):
    id: int
    player_name: Optional[str] = None
    player_espn_id: Optional[str] = None
    stat_type: Optional[str] = None
    line: Optional[float] = None
    pick: str
    leg_status: str = "pending"  # pending | hit | miss | void
    actual_value: Optional[float] = None
    void_reason: Optional[str] = None
    live_value: Optional[float] = None


class SGPResultResponse(BaseModel):
    status: str  # win | loss | refund
    hits: Optional[int] = None
    effective_legs: Optional[int] = None
    total_legs: int
    total_multiplier: Optional[float] = None
    returned: int
    profit: int
    void_reason: Optional[str] = None
    note: Optional[str] = None


class SGPTierResponse(BaseModel):
    hits: int
    total: int
    profit: int


class ParlayLegResponse(BaseModel):
    id: int
    sport: str
    game_id: str
    game_name: Optional[str] = None
    market: str
    pick: str
    line: Optional[float] = None
    display_line: Optional[float] = None
    odds_at_pick: int
    leg_status: str
    void_reason: Optional[str] = None
    game_start_time: Optional[str] = None
    game_state: Optional[str] = None
    home_abbr: Optional[str] = None
    away_abbr: Optional[str] = None
    home_score: Optional[int] = None
    away_score: Optional[int] = None
    status_detail: Optional[str] = None
    cover_hint: Optional[str] = None
    placed_live: Optional[bool] = None
    odds_source: Optional[str] = None
    odds_provider: Optional[str] = None
    odds_as_of: Optional[str] = None


class PredictionResponse(BaseModel):
    id: int
    game_id: str
    game_name: str
    sport: Optional[str] = None
    prediction_type: str
    pick: str
    confidence: float
    play_type: Optional[str] = None
    wager_amount: Optional[float] = None
    payout_multiplier: Optional[float] = None
    game_start_time: Optional[str]
    is_locked: bool
    is_correct: Optional[bool]
    points_awarded: int
    created_at: str
    sgp_legs: Optional[list[SGPLegResponse]] = None
    sgp_result: Optional[SGPResultResponse] = None
    sgp_tiers: Optional[list[SGPTierResponse]] = None
    parlay_legs: Optional[list[ParlayLegResponse]] = None
    parlay_status: Optional[str] = None
    parlay_busted: Optional[bool] = None
    parlay_decimal: Optional[float] = None
    parlay_american: Optional[int] = None
    placed_live: Optional[bool] = None
    odds_source: Optional[str] = None
    odds_provider: Optional[str] = None
    odds_as_of: Optional[str] = None

    class Config:
        from_attributes = True


class UserPredictionsResponse(BaseModel):
    predictions: list[PredictionResponse]
    total_points: int
    accuracy: float


class LeaderboardEntryResponse(BaseModel):
    user_id: int
    username: str
    display_name: Optional[str]
    total_points: int
    predictions_made: int
    predictions_correct: int
    accuracy: float
    rank: int
    points_wagered: int
    points_won: int
    net_points: int
    roi: float
    current_streak: int
    
    class Config:
        from_attributes = True


class LeaderboardResponse(BaseModel):
    week: int
    season: int
    entries: list[LeaderboardEntryResponse]
    lastUpdated: str


class GameOddsResponse(BaseModel):
    game_id: str
    sport: str
    home_ml_odds: Optional[int] = None
    away_ml_odds: Optional[int] = None
    home_ml_prob: Optional[float] = None
    away_ml_prob: Optional[float] = None
    spread: Optional[float] = None
    spread_odds: Optional[int] = None
    spread_away_odds: Optional[int] = None
    total: Optional[float] = None
    over_odds: Optional[int] = None
    under_odds: Optional[int] = None
    source: Optional[str] = None
    fetched_at: Optional[str] = None


class WeeklyBalancePoint(BaseModel):
    season: int
    week: int
    week_start: str
    balance: int


class BetTypeStats(BaseModel):
    type: str
    wins: int
    losses: int
    net_points: int


class RecentPickStat(BaseModel):
    id: int
    sport: str
    type: str
    game_name: str
    pick: str
    won: bool
    stake: int
    net_points: int
    settled_at: Optional[str] = None


class MyStatsResponse(BaseModel):
    current_balance: int
    weekly_allotment: int
    week: int
    season: int
    weekly: list[WeeklyBalancePoint]
    by_type: list[BetTypeStats]
    wins: int = 0
    losses: int = 0
    win_rate: Optional[float] = None
    total_staked: int = 0
    total_net: int = 0
    roi_pct: Optional[float] = None
    recent_picks: list[RecentPickStat] = []


class BankrollResponse(BaseModel):
    week: int
    season: int
    weekly_allotment: int
    running_balance: int
    current_balance: int
    picks_made: int
    min_picks_per_week: int
    picks_remaining: int


class PlayerPropResponse(BaseModel):
    id: int
    game_id: str
    sport: str
    player_id: str
    player_name: str
    team: str
    stat_type: str
    line: float
    price: Optional[int] = None
    source: Optional[str] = None
    fetched_at: Optional[datetime] = None
    player_espn_id: Optional[str] = None
    sgp_supported: bool = False

    class Config:
        from_attributes = True

    @model_validator(mode="after")
    def _set_sgp_supported(self):
        self.sgp_supported = sgp.is_supported_market(self.sport, self.stat_type)
        return self


class PlayerPropCreate(BaseModel):
    player_id: str
    player_name: str
    team: str
    stat_type: str
    line: float
    price: Optional[int] = None
    source: Optional[str] = None


class SGPPickCreate(BaseModel):
    player_prop_id: int
    pick: Literal["more", "less"]


class SGPPredictionCreate(BaseModel):
    play_type: str  # power or flex
    wager_amount: float = 100.0
    picks: list[SGPPickCreate]


class AdviceRequest(BaseModel):
    prediction_type: str   # moneyline | spread | over_under
    pick: str              # team abbr, OVER, UNDER
    wager_amount: float = 10.0
    odds: Optional[dict] = None  # odds from the UI; used when DB record is missing


class AdviceResponse(BaseModel):
    advice: str
    cached: bool
    pick: str
    prediction_type: str
    odds: Optional[str] = None
    to_win: Optional[float] = None
    data_status: Optional[dict] = None


async def _cached_live(cache, key, fetch):
    """Route cache of LiveResult. Switch on: only fresh results are stored; off: store as before."""
    cached = cache.get(key)
    if cached is not None:
        return cached
    live = await fetch()
    if (live.freshness == "fresh" or not settings.live_fallback_enabled) and not live.unmapped:
        cache[key] = live
    return live


# Endpoints
@app.get("/games", response_model=GamesResponse)
async def get_games(response: Response):
    """Get all NFL games for the current week with scores and status."""
    live = await _cached_live(scoreboard_cache, "scoreboard", live_gateway.for_sport("nfl").scoreboard)
    live_gateway.apply_provenance(response, live)
    return live.body


@app.get("/games/live", response_model=GamesResponse)
async def get_live_games(response: Response):
    """Get only games that are currently in progress."""
    live = await _cached_live(scoreboard_cache, "scoreboard", live_gateway.for_sport("nfl").scoreboard)
    live_gateway.apply_provenance(response, live)
    result = copy.deepcopy(live.body)
    result["games"] = [g for g in result["games"] if g["isLive"]]
    return result


def _no_store_if_incomplete(response: Response, live, complete: bool) -> None:
    """Substitute (db/nflverse) responses that are empty or in progress are never publicly cached."""
    if live.source in ("db", "nflverse") and not complete:
        response.headers["Cache-Control"] = "no-store"


@app.get("/games/{game_id}", response_model=GameDetail)
async def get_game_detail(game_id: str, response: Response):
    """Get detailed info for a specific game including play-by-play, drives, and stat leaders."""
    game_id = validate_game_id_or_raise(game_id)
    live = await _cached_live(game_cache, game_id, lambda: live_gateway.for_sport("nfl").summary(game_id))
    live_gateway.apply_provenance(response, live)
    from src.data import db_substitutes
    _no_store_if_incomplete(response, live, db_substitutes.is_final_summary(live.body))
    return live.body


@app.get("/games/{game_id}/plays", response_model=PlaysResponse)
async def get_game_plays(
    game_id: str,
    response: Response,
    limit: int = Query(50, ge=1, le=500, description="Number of plays to return"),
    offset: int = Query(0, ge=0, description="Number of plays to skip"),
):
    """Get play-by-play data for a specific game with pagination."""
    game_id = validate_game_id_or_raise(game_id)
    live = await live_gateway.for_sport("nfl").plays(game_id, limit=limit, offset=offset)
    live_gateway.apply_provenance(response, live)
    return live.body


@app.get("/games/{game_id}/boxscore", response_model=BoxScoreResponse)
async def get_game_boxscore(game_id: str, response: Response):
    """Get full box score with player and team statistics."""
    game_id = validate_game_id_or_raise(game_id)
    live = await live_gateway.for_sport("nfl").boxscore(game_id)
    live_gateway.apply_provenance(response, live)
    body = live.body if isinstance(live.body, dict) else {}
    complete = bool((body.get("homeTeam") or {}).get("categories")
                    or (body.get("awayTeam") or {}).get("categories"))
    _no_store_if_incomplete(response, live, complete)
    return live.body


SSE_POLL_INTERVAL_SECONDS = 10

# One upstream polling loop per watched resource, shared by every connected viewer.
stream_hub = SharedStreams()


def _snapshot_signature(payload: dict) -> str:
    """Stable signature of a snapshot, ignoring the volatile lastUpdated timestamp."""
    return json.dumps({k: v for k, v in payload.items() if k != "lastUpdated"}, sort_keys=True, default=str)


class _GatewaySSESource:
    """SSE source adapter: reads through LiveGateway and remembers the last (source, freshness)."""

    def __init__(self, sport: str):
        self._gw = live_gateway.for_sport(sport)
        self.last_provenance = None

    async def get_game_summary(self, game_id: str):
        live = await self._gw.summary(game_id)
        self.last_provenance = (live.source, live.freshness)
        return live.body

    async def get_scoreboard(self):
        live = await self._gw.scoreboard()
        self.last_provenance = (live.source, live.freshness)
        return live.body


def _provenance_event(source, last_prov):
    """Return (event_or_None, new_last_prov). Only with the switch on and only on change."""
    prov = getattr(source, "last_provenance", None)
    if not settings.live_fallback_enabled or prov is None or prov == last_prov:
        return None, last_prov
    return {"event": "provenance",
            "data": json.dumps({"source": prov[0], "freshness": prov[1]})}, prov


async def _sse_game_stream(source, game_id: str):
    """Yield full GameDetail snapshots ('update') on change; 'end' once final.

    Never emits an event named 'error' (collides with EventSource's native error event).
    """
    last_sig = None
    last_prov = None
    while True:
        try:
            current = await source.get_game_summary(game_id)
            snapshot = GameDetail.model_validate(current).model_dump()
            prov_ev, last_prov = _provenance_event(source, last_prov)
            if prov_ev:
                yield prov_ev
            sig = _snapshot_signature(snapshot)
            if sig != last_sig:
                last_sig = sig
                yield {"event": "update", "data": json.dumps(snapshot)}
            if (snapshot.get("status") or {}).get("state") == "post":
                yield {"event": "end", "data": "{}"}
                return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            yield {"event": "upstream_error", "data": json.dumps({"error": str(e)})}
        await asyncio.sleep(SSE_POLL_INTERVAL_SECONDS)


async def _sse_scoreboard_stream(source):
    """Yield full scoreboard snapshots ('scoreboard') whenever they change. Never terminates."""
    last_sig = None
    last_prov = None
    while True:
        try:
            snapshot = GamesResponse.model_validate(await source.get_scoreboard()).model_dump()
            prov_ev, last_prov = _provenance_event(source, last_prov)
            if prov_ev:
                yield prov_ev
            sig = _snapshot_signature(snapshot)
            if sig != last_sig:
                last_sig = sig
                yield {"event": "scoreboard", "data": json.dumps(snapshot)}
        except asyncio.CancelledError:
            raise
        except Exception as e:
            yield {"event": "upstream_error", "data": json.dumps({"error": str(e)})}
        await asyncio.sleep(SSE_POLL_INTERVAL_SECONDS)


@app.get("/stream/scoreboard")
async def stream_scoreboard(sport: str = Query("nfl", pattern="^(nfl|nba|mlb)$")):
    """SSE stream of full scoreboard snapshots for a sport (event: scoreboard)."""
    _source_for(sport)  # unsupported sports still fail with 400 before streaming
    return EventSourceResponse(stream_hub.subscribe(
        ("scoreboard", sport), lambda: _sse_scoreboard_stream(_GatewaySSESource(sport))))


@app.get("/games/{game_id}/stream")
async def stream_game(game_id: str):
    """SSE stream of full GameDetail snapshots (events: update, end, upstream_error)."""
    game_id = validate_game_id_or_raise(game_id)
    return EventSourceResponse(stream_hub.subscribe(
        ("game", "nfl", game_id), lambda: _sse_game_stream(_GatewaySSESource("nfl"), game_id)))


@app.get("/news", response_model=NewsResponse)
async def get_news(team: Optional[str] = None):
    """Get NFL news, optionally filtered by team name."""
    if team:
        team = validate_team_name_or_raise(team)
    if "news" in news_cache and not team:
        return news_cache["news"]
    result = await data.get_news(team_filter=team)
    if not team:
        news_cache["news"] = result
    return result


# NBA Endpoints
@app.get("/nba/games", response_model=GamesResponse)
async def get_nba_games(response: Response):
    """Get all NBA games for the current day with scores and status."""
    live = await _cached_live(nba_scoreboard_cache, "scoreboard", live_gateway.for_sport("nba").scoreboard)
    live_gateway.apply_provenance(response, live)
    return live.body


@app.get("/nba/games/live", response_model=GamesResponse)
async def get_live_nba_games(response: Response):
    """Get only NBA games that are currently in progress."""
    live = await _cached_live(nba_scoreboard_cache, "scoreboard", live_gateway.for_sport("nba").scoreboard)
    live_gateway.apply_provenance(response, live)
    result = copy.deepcopy(live.body)
    result["games"] = [g for g in result["games"] if g["isLive"]]
    return result


@app.get("/nba/games/{game_id}", response_model=GameDetail)
async def get_nba_game_detail(game_id: str, response: Response):
    """Get detailed info for a specific NBA game including play-by-play and stat leaders."""
    game_id = validate_game_id_or_raise(game_id)
    live = await _cached_live(nba_game_cache, game_id, lambda: live_gateway.for_sport("nba").summary(game_id))
    live_gateway.apply_provenance(response, live)
    return live.body


@app.get("/nba/games/{game_id}/plays", response_model=PlaysResponse)
async def get_nba_game_plays(
    game_id: str,
    response: Response,
    limit: int = Query(50, ge=1, le=500, description="Number of plays to return"),
    offset: int = Query(0, ge=0, description="Number of plays to skip"),
):
    """Get play-by-play data for a specific NBA game with pagination."""
    game_id = validate_game_id_or_raise(game_id)
    live = await live_gateway.for_sport("nba").plays(game_id, limit=limit, offset=offset)
    live_gateway.apply_provenance(response, live)
    return live.body


@app.get("/nba/games/{game_id}/boxscore", response_model=BoxScoreResponse)
async def get_nba_game_boxscore(game_id: str, response: Response):
    """Get full NBA box score with player and team statistics."""
    game_id = validate_game_id_or_raise(game_id)
    live = await live_gateway.for_sport("nba").boxscore(game_id)
    live_gateway.apply_provenance(response, live)
    return live.body


@app.get("/nba/games/{game_id}/stream")
async def stream_nba_game(game_id: str):
    """SSE stream of full NBA GameDetail snapshots (events: update, end, upstream_error)."""
    game_id = validate_game_id_or_raise(game_id)
    return EventSourceResponse(stream_hub.subscribe(
        ("game", "nba", game_id), lambda: _sse_game_stream(_GatewaySSESource("nba"), game_id)))


@app.get("/nba/news", response_model=NewsResponse)
async def get_nba_news(team: Optional[str] = None):
    """Get NBA news, optionally filtered by team name."""
    if team:
        team = validate_team_name_or_raise(team)
    if "news" in nba_news_cache and not team:
        return nba_news_cache["news"]
    result = await nba_data.get_news(team_filter=team)
    if not team:
        nba_news_cache["news"] = result
    return result


# Player router (/players/{sport}/{espn_id}); the legacy 3-segment ESPN gamelog routes are gone.
from src.api.players import router as players_router  # noqa: E402
app.include_router(players_router)

# Admin and analytics routers are included AFTER the legacy routes (same ordering convention as
# players_router). Every /admin route is guarded by the router-level admin role + CSRF header.
from src.api.admin import router as admin_router  # noqa: E402
from src.api.analytics import router as analytics_router  # noqa: E402
from src.api.sportradar import router as sportradar_router  # noqa: E402
app.include_router(admin_router)
app.include_router(analytics_router)
app.include_router(sportradar_router)
from src.api.nfl_pins import router as nfl_pins_router  # noqa: E402
from src.api.nfl_players import router as nfl_players_router  # noqa: E402
from src.api.nfl_teams import router as nfl_teams_router  # noqa: E402
from src.api.nfl_spatial import router as nfl_spatial_router  # noqa: E402
app.include_router(nfl_players_router)
app.include_router(nfl_teams_router)
app.include_router(nfl_spatial_router)
app.include_router(nfl_pins_router)
# --- Phase 14: NBA analytics (read-only router under /analytics/nba) ---
from src.api.nba_analytics import router as nba_analytics_router  # noqa: E402
app.include_router(nba_analytics_router)
from src.api.lab import router as lab_router  # noqa: E402
from src.api.lab_public import nba_router as lab_public_nba_router, router as lab_public_router  # noqa: E402
app.include_router(lab_router)          # Phase 15 plan 10: analyst list and admin freeze/publish/retire
from src.api.lab_runs import router as lab_runs_router  # noqa: E402
app.include_router(lab_runs_router)      # Phase 15.1 plan 18: analyst runs and the catalog
from src.api.lab_exports import router as lab_exports_router  # noqa: E402
app.include_router(lab_exports_router)   # Phase 15.1 plan 22: CSV data pulls
app.include_router(lab_public_router)   # Phase 15 plan 10: public published-model read route
app.include_router(lab_public_nba_router)  # Phase 15.1: public NBA published-model read route
from src.api.nfl_schedule import router as nfl_schedule_router  # noqa: E402
app.include_router(nfl_schedule_router)  # Phase 15: public NFL schedule (season + week selector), read-only
from src.api.nba_schedule import router as nba_schedule_router  # noqa: E402
app.include_router(nba_schedule_router)  # Phase 15.1: public NBA schedule (season, date slate, lookup), read-only
from src.api.standings import router as standings_router  # noqa: E402
app.include_router(standings_router)  # Phase 18: public Leagues page standings, bracket, default sport
from src.api.game_insights import router as game_insights_router  # noqa: E402
app.include_router(game_insights_router)  # Public read-only insights & Model Lab
from src.api.analyst import router as analyst_router  # noqa: E402
app.include_router(analyst_router)  # Embedded Gemini Analyst endpoints


def _sgp_multiplier(play_type: str, picks_count: int) -> Optional[float]:
    """Total-return multiplier when all legs hit (None if invalid). Delegates to src.core.sgp."""
    if not sgp.valid_leg_count(play_type, picks_count):
        return None
    return sgp.payout_total(play_type, picks_count, picks_count)


@app.get("/sgp/payout-tables")
async def get_sgp_payout_tables():
    """Single source of truth for Power/Flex total-return payout tables."""
    return sgp.payout_tables_json()


def _validate_sgp_payload(payload: "SGPPredictionCreate") -> None:
    if payload.play_type not in ("power", "flex"):
        raise HTTPException(status_code=400, detail="Invalid play type or picks count")
    n = len(payload.picks)
    if n < 2 or n > 6:
        raise HTTPException(status_code=400, detail="SGP requires 2 to 6 picks")
    if not sgp.valid_leg_count(payload.play_type, n):
        raise HTTPException(status_code=400, detail="Invalid play type or picks count")
    ids = [p.player_prop_id for p in payload.picks]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail="Duplicate player prop selection")


def _resolve_sgp_user(db: Session, request: Request):
    return resolve_request_user(db, request)


def _sgp_fields(db: Session, pred, live_by_leg: Optional[dict] = None) -> dict:
    """SGP leg/result/tier fields for a PredictionResponse (all None for straight picks)."""
    if pred.prediction_type != "sgp":
        return {}
    from src.models import PlayerProp
    live_by_leg = live_by_leg or {}
    legs = []
    for leg in sorted(pred.sgp_picks, key=lambda x: x.id):
        name, stat, line = leg.player_name, leg.stat_type, leg.line
        if stat is None or line is None or name is None:
            prop = db.get(PlayerProp, leg.player_prop_id) if leg.player_prop_id else None
            if prop is not None:
                name = name if name is not None else prop.player_name
                stat = stat if stat is not None else prop.stat_type
                line = line if line is not None else prop.line
        legs.append(SGPLegResponse(
            id=leg.id, player_name=name, player_espn_id=leg.player_espn_id, stat_type=stat,
            line=line, pick=leg.pick, leg_status=leg.leg_status or "pending",
            actual_value=leg.actual_value, void_reason=leg.void_reason,
            live_value=live_by_leg.get(leg.id) if not pred.resolved_at else None,
        ))
    n = len(legs)
    result = None
    if pred.resolved_at is not None:
        wager = pred.wager_amount or 0
        mult = pred.sgp_total_multiplier
        status = "refund" if pred.is_correct is None else ("win" if pred.is_correct else "loss")
        note = None
        if pred.void_reason and pred.void_reason not in ("flex_below_3_legs", "too_few_legs"):
            note = f"Entry voided ({pred.void_reason}) - refunded"
        else:
            try:
                note = sgp.settle_entry(pred.play_type, [l.leg_status for l in legs]).note
            except ValueError:
                note = None
        result = SGPResultResponse(
            status=status, hits=pred.sgp_hits, effective_legs=pred.sgp_effective_legs,
            total_legs=n, total_multiplier=mult,
            returned=round(wager * mult) if mult is not None else (round(wager) if status == "refund" else 0),
            profit=pred.points_awarded or 0, void_reason=pred.void_reason, note=note,
        )
    tiers = None
    if pred.play_type in ("power", "flex"):
        tiers = [SGPTierResponse(**t) for t in sgp.tier_preview(pred.play_type, n, pred.wager_amount or 0)]
    return {"sgp_legs": legs, "sgp_result": result, "sgp_tiers": tiers}


async def _live_sgp_values(preds) -> dict:
    """{prediction_id: {leg_id: live_value}} for unresolved SGPs on in-progress games.

    Uses the cached game summary + boxscore only; any failure yields no live values.
    """
    from src.core.sgp_live import live_leg_values
    now = datetime.utcnow()
    open_preds = [
        p for p in preds
        if p.prediction_type == "sgp" and p.resolved_at is None
        and p.game_start_time is not None and p.game_start_time <= now
    ]
    out: dict = {}
    by_game: dict = {}
    for p in open_preds:
        by_game.setdefault((p.sport, p.game_id), []).append(p)
    for (sport, game_id), group in by_game.items():
        try:
            source = SPORT_DATA.get(sport)
            if source is None:
                continue
            summary = await source.get_game_summary(game_id)
            if ((summary or {}).get("status") or {}).get("state") != "in":
                continue
            box = await source.get_boxscore(game_id)
            for p in group:
                legs = [
                    {"key": leg.id, "stat_type": leg.stat_type, "player_espn_id": leg.player_espn_id,
                     "player_name": leg.player_name}
                    for leg in p.sgp_picks if leg.stat_type
                ]
                out[p.id] = live_leg_values(sport, box, legs)
        except Exception:
            logger.warning("Live SGP values unavailable for %s %s", sport, game_id, exc_info=True)
    return out


async def _live_parlay_state(preds) -> dict:
    """{(sport, game_id): live info} for pending legs of unresolved parlays on started games."""
    now = datetime.utcnow()
    keys = set()
    for p in preds:
        if p.prediction_type != "parlay" or p.resolved_at is not None:
            continue
        for leg in p.parlay_legs:
            if (leg.leg_status or "pending") != "pending" or leg.home_score_final is not None:
                continue
            if leg.game_start_time is not None and leg.game_start_time <= now:
                keys.add((leg.sport, leg.game_id))
    out: dict = {}
    for sport, game_id in keys:
        try:
            source = SPORT_DATA.get(sport)
            if source is None:
                continue
            summary = await source.get_game_summary(game_id)
            if not summary:
                continue
            status = summary.get("status") or {}
            home = summary.get("homeTeam") or {}
            away = summary.get("awayTeam") or {}
            detail = status.get("detail")
            if not detail and status.get("period"):
                detail = f"Q{status.get('period')} {status.get('clock') or ''}".strip()
            out[(sport, game_id)] = {
                "state": status.get("state"),
                "home_abbr": home.get("abbreviation"),
                "away_abbr": away.get("abbreviation"),
                "home_score": home.get("score"),
                "away_score": away.get("score"),
                "detail": detail,
            }
        except Exception:
            logger.warning("Live parlay state unavailable for %s %s", sport, game_id, exc_info=True)
    return out


def _as_int(v) -> Optional[int]:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _parlay_fields(pred, live: Optional[dict] = None) -> dict:
    """Parlay leg/status fields for a PredictionResponse ({} for non-parlay picks)."""
    if pred.prediction_type != "parlay":
        return {}
    from src.core import parlay as parlay_core
    live = live or {}
    legs = []
    for leg in sorted(pred.parlay_legs, key=lambda x: x.id):
        status = leg.leg_status or "pending"
        info = {}
        if leg.home_score_final is not None and leg.away_score_final is not None:
            info = {"state": "post", "home_score": leg.home_score_final,
                    "away_score": leg.away_score_final}
        elif pred.resolved_at is None and status == "pending":
            info = live.get((leg.sport, leg.game_id)) or {}
        home_abbr, away_abbr = info.get("home_abbr"), info.get("away_abbr")
        hs, as_ = _as_int(info.get("home_score")), _as_int(info.get("away_score"))
        state = info.get("state")
        display_line = leg.line
        if (leg.market == "spread" and leg.line is not None and away_abbr
                and (leg.pick or "").upper() == away_abbr.upper()):
            display_line = -leg.line
        hint = None
        if state == "in" and status == "pending" and hs is not None and as_ is not None:
            hint = parlay_core.cover_hint(leg.market, leg.pick, home_abbr or "", away_abbr or "",
                                          hs, as_, leg.line)
        legs.append(ParlayLegResponse(
            id=leg.id, sport=leg.sport, game_id=leg.game_id, game_name=leg.game_name,
            market=leg.market, pick=leg.pick, line=leg.line, display_line=display_line,
            odds_at_pick=leg.odds_at_pick, leg_status=status, void_reason=leg.void_reason,
            game_start_time=leg.game_start_time.isoformat() if leg.game_start_time else None,
            game_state=state, home_abbr=home_abbr, away_abbr=away_abbr,
            home_score=hs, away_score=as_, status_detail=info.get("detail"), cover_hint=hint,
            placed_live=leg.placed_live, odds_source=leg.odds_source, odds_provider=leg.odds_provider,
            odds_as_of=leg.odds_as_of.isoformat() if leg.odds_as_of else None,
        ))
    if pred.resolved_at is None:
        pstatus = "open"
    elif pred.is_correct is None:
        pstatus = "void" if pred.void_reason else "refund"
    else:
        pstatus = "won" if pred.is_correct else "lost"
    decimal = pred.parlay_decimal_final or pred.parlay_decimal_placed
    return {
        "parlay_legs": legs,
        "parlay_status": pstatus,
        "parlay_busted": parlay_core.is_busted([l.leg_status for l in legs]),
        "parlay_decimal": decimal,
        "parlay_american": parlay_core.decimal_to_american(decimal) if decimal and decimal > 1 else 0,
    }


def _create_sgp_parlay(db: Session, sport: str, game: dict, game_id: str,
                       payload: "SGPPredictionCreate", user) -> "PredictionResponse":
    """Shared SGP creation: validate props/markets, snapshot legs, write the parlay."""
    from src.models import Prediction, PlayerProp, SGPPick
    from src.data.player_queries import match_players_by_names
    _validate_sgp_payload(payload)
    bankroll = _enforce_bankroll_or_raise(db, user)

    prop_ids = [p.player_prop_id for p in payload.picks]
    props = db.query(PlayerProp).filter(PlayerProp.id.in_(prop_ids)).all()
    props_by_id = {p.id: p for p in props}
    if len(props_by_id) != len(prop_ids):
        raise HTTPException(status_code=400, detail="Invalid player prop selection")
    for prop in props_by_id.values():
        if prop.game_id != game_id or prop.sport != sport:
            raise HTTPException(status_code=400, detail="Prop does not belong to this game")
        if not sgp.is_supported_market(sport, prop.stat_type):
            raise HTTPException(status_code=400, detail="This market is not available for SGP")
    if sport == "nfl":
        # NFL legs follow the 8h price-age refusal (null fetched_at is not refused)
        for prop in props_by_id.values():
            if prop.fetched_at is not None and _odds_age_stale(prop.fetched_at.isoformat()):
                raise HTTPException(status_code=400, detail={
                    "code": "odds_stale",
                    "message": "Odds are out of date. Refresh the odds and try again."})
    seen_legs = set()
    for prop in props_by_id.values():
        leg_key = (prop.player_name, prop.stat_type)
        if leg_key in seen_legs:
            raise HTTPException(status_code=400, detail="Only one leg per player and stat is allowed in a parlay")
        seen_legs.add(leg_key)

    try:
        names = sorted({p.player_name for p in props if p.player_name})
        espn_ids = match_players_by_names(db, sport, names) if names else {}
    except Exception:
        espn_ids = {}

    n = len(payload.picks)
    # Stored multiplier is profit (total - 1)
    db_prediction = Prediction(
        game_id=game_id,
        sport=sport,
        game_name=clip(game.get("name", ""), COLUMN_LIMITS["predictions.game_name"]),
        prediction_type="sgp",
        pick="SGP",
        confidence=1.0,
        play_type=payload.play_type,
        wager_amount=payload.wager_amount,
        payout_multiplier=round(sgp.all_hit_profit_multiplier(payload.play_type, n), 4),
        scoring_version=2,
        game_start_time=_as_naive_utc(game.get("startTime")),
        is_locked=False,
    )
    db_prediction.users.append(user)
    db.add(db_prediction)
    db.commit()
    db.refresh(db_prediction)
    _record_pick(db, bankroll)

    for item in payload.picks:
        prop = props_by_id[item.player_prop_id]
        db.add(SGPPick(
            prediction_id=db_prediction.id,
            player_prop_id=prop.id,
            pick=item.pick,
            stat_type=prop.stat_type,
            line=prop.line,
            player_name=prop.player_name,
            player_espn_id=espn_ids.get(prop.player_name),
            leg_status="pending",
        ))
    db.commit()

    return PredictionResponse(
        id=db_prediction.id,
        game_id=db_prediction.game_id,
        game_name=db_prediction.game_name,
        prediction_type=db_prediction.prediction_type,
        pick=db_prediction.pick,
        confidence=db_prediction.confidence,
        play_type=db_prediction.play_type,
        wager_amount=db_prediction.wager_amount,
        payout_multiplier=db_prediction.payout_multiplier,
        game_start_time=str(db_prediction.game_start_time) if db_prediction.game_start_time else None,
        is_locked=db_prediction.is_locked,
        is_correct=db_prediction.is_correct,
        points_awarded=db_prediction.points_awarded,
        created_at=db_prediction.created_at.isoformat() if db_prediction.created_at else "",
        **_sgp_fields(db, db_prediction),
    )


def american_to_payout_multiplier(odds: Optional[int]) -> Optional[float]:
    """Convert American odds to profit multiplier (stake NOT included).

    payout = wager * multiplier  (profit only — stake is separate)

    Examples:
      +250  ->  2.5   (bet $100, win $250 profit)
      -110  ->  0.909 (bet $100, win $90.9 profit)
      +150  ->  1.5   (bet $10,  win $15 profit)
    """
    if odds is None or odds == 0:
        return None
    if odds > 0:
        return round(odds / 100, 4)
    return round(100 / abs(odds), 4)


def _get_prediction_multiplier(
    prediction_type: str,
    pick: str,
    game: dict,
    odds_record,
) -> Optional[float]:
    """Return the payout multiplier for a prediction based on type, pick, and stored odds."""
    if odds_record is None:
        return None
    pick_upper = pick.upper()
    if prediction_type == "moneyline":
        home_abbr = ((game.get("homeTeam") or {}).get("abbreviation") or "").upper()
        if pick_upper == home_abbr:
            return american_to_payout_multiplier(odds_record.home_ml_odds)
        return american_to_payout_multiplier(odds_record.away_ml_odds)
    if prediction_type == "spread":
        # spread_odds is the home-side price; the away side has its own price when known.
        home_abbr = ((game.get("homeTeam") or {}).get("abbreviation") or "").upper()
        away_price = getattr(odds_record, "spread_away_odds", None)
        if pick_upper != home_abbr and away_price is not None:
            return american_to_payout_multiplier(away_price)
        return american_to_payout_multiplier(odds_record.spread_odds)
    if prediction_type == "over_under":
        if pick_upper == "OVER":
            return american_to_payout_multiplier(odds_record.over_odds)
        return american_to_payout_multiplier(odds_record.under_odds)
    return None


def _team_abbrs(game: dict) -> tuple[str, str]:
    """(home, away) abbreviations from a game summary."""
    return (
        (game.get("homeTeam") or {}).get("abbreviation") or "",
        (game.get("awayTeam") or {}).get("abbreviation") or "",
    )


def _odds_moved_error(moved: list[dict]) -> HTTPException:
    """409 shared by parlays and straight picks; body {"error": {code, message, moved}}."""
    return HTTPException(
        status_code=409,
        detail={"code": "odds_moved", "message": "Odds changed. Review the new prices.", "moved": moved},
    )


async def _price_pregame_straight(game_id: str, sport: str, game: dict, prediction: PredictionCreate) -> tuple[dict, int]:
    """Price a pregame straight pick from the same source the slip shows (stored odds first), and
    refuse it with 409 odds_moved when that differs from what the client was shown.

    Returns (current odds dict, current American price). Nothing is written here. The stored
    GameOdds row (Odds API) is consulted first for NFL and MLB, then ESPN; a row older than
    ODDS_MAX_AGE is refused. NBA prices from ESPN only (D-30R-2). NFL picks stay placeable only while the lab odds snapshot job runs
    (main._run_lab_odds_snapshot, lab_odds_snapshot_enabled). Reuses the parlay pricing and moved-price helpers.
    """
    from src.core import parlay

    label = game.get("name") or game_id
    if prediction.shown_odds is None:
        raise HTTPException(
            status_code=400,
            detail={"code": "odds_required", "message": "Send the odds you were shown (shown_odds)."},
        )
    home, away = _team_abbrs(game)
    market = prediction.prediction_type
    try:
        parlay.leg_home_line(market, prediction.pick, home, away, prediction.shown_line)  # validates market and pick
        try:
            odds_resp, _ = await _get_game_odds_response(game_id, sport)
        except HTTPException as e:
            if e.status_code == 404:
                raise HTTPException(status_code=400, detail=f"Odds not available for {label}")
            raise
        _assert_odds_fresh(odds_resp, sport)
        odds = odds_resp.model_dump()
        cur_line, cur_odds = parlay.current_leg_price(odds, home, away, market, prediction.pick)
        if cur_odds is None or (market != "moneyline" and cur_line is None):
            raise HTTPException(status_code=400, detail=f"Odds not available for {label}")
        moved = parlay.find_moved_legs([{
            "sport": sport, "game_id": game_id, "market": market,
            "pick": prediction.pick, "home_abbr": home, "away_abbr": away,
            "shown_line": prediction.shown_line, "shown_odds": prediction.shown_odds,
            "cur_home_line": cur_line, "cur_odds": cur_odds,
        }])
    except parlay.ParlayError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if moved:
        raise _odds_moved_error(moved)
    return odds, cur_odds


def _iso_z(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() + "Z" if value is not None else None


async def _place_live_straight(db: Session, user, sport: str, game_id: str, prediction: PredictionCreate):
    """Place a live straight pick (moneyline/spread/over_under) priced from a fresh server quote.

    Order: (1) validation needing no game data, (2) the require_fresh game read (first and only
    game read), phase, kickoff, (3) pick validation, (4) bankroll, (5) odds fetch, (6) pricing.
    Nothing is written before the Prediction row at the very end.
    """
    from src.core import parlay
    from src.models import Prediction

    market = prediction.prediction_type
    if market not in live_odds.MARKETS:
        raise _live_error(400, "live_market_unsupported", "Live betting supports moneyline, spread and total only.")
    if prediction.shown_odds is None or (market != "moneyline" and prediction.shown_line is None):
        raise _live_error(400, "odds_required", "Send the odds and line you were shown (shown_odds, shown_line).")

    try:
        game = await _source_for(sport).get_game_summary(game_id, require_fresh=True)
    except HTTPException:
        raise
    except Exception:
        game = None
    if not game:
        raise _live_refusal(400, "live_unavailable")
    if sport == "mlb":
        _assert_pickable(game, "mlb")
    phase = _game_phase(game)
    if phase == "final":
        raise _live_refusal(400, "game_final")
    if phase != "live":
        raise _live_refusal(400, "live_unavailable")
    kickoff = _live_kickoff_or_raise(game)

    home, away = _team_abbrs(game)
    try:
        parlay.leg_home_line(market, prediction.pick, home, away, prediction.shown_line)
    except parlay.ParlayError as e:
        raise HTTPException(status_code=400, detail=str(e))

    bankroll = _enforce_bankroll_or_raise(db, user)

    result = await live_quotes.get_live_quote(sport, game_id, game, require_fresh=True)
    if result.status != "ok" or not result.quote:
        raise _live_refusal(400, "live_unavailable")
    quote = result.quote
    now = _live_now()
    try:
        live_quotes.assert_market_live(quote, market, now)
    except live_quotes.LiveQuoteError as e:
        code = e.code if e.code in ("live_off", "live_stale") else "live_unavailable"
        raise _live_refusal(400, code)

    cur_line, cur_odds = live_odds.live_price(quote, market, prediction.pick, home, away)
    if cur_odds is None or (market != "moneyline" and cur_line is None):
        raise _live_refusal(400, "live_unavailable")

    try:
        moved = parlay.find_moved_legs([{
            "sport": sport, "game_id": game_id, "market": market,
            "pick": prediction.pick, "home_abbr": home, "away_abbr": away,
            "shown_line": prediction.shown_line, "shown_odds": prediction.shown_odds,
            "cur_home_line": cur_line, "cur_odds": cur_odds,
        }])
    except parlay.ParlayError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if moved:
        for m in moved:
            m["new_provider"] = quote.get("provider")
            m["new_fetched_at"] = _iso_z(quote.get("fetched_at"))
        raise _odds_moved_error(moved)

    multiplier = american_to_payout_multiplier(cur_odds)
    if multiplier is None:
        raise _live_refusal(400, "live_unavailable")

    db_prediction = Prediction(
        game_id=game_id,
        sport=sport,
        game_name=clip(game.get("name", ""), COLUMN_LIMITS["predictions.game_name"]),
        prediction_type=market,
        pick=prediction.pick,
        confidence=prediction.confidence,
        play_type=prediction.play_type,
        wager_amount=prediction.wager_amount or 100.0,
        payout_multiplier=multiplier,
        game_start_time=kickoff,
        line_spread=cur_line if market == "spread" else None,
        line_total=cur_line if market == "over_under" else None,
        is_locked=False,
        placed_live=True,
        odds_source=quote.get("source"),
        odds_provider=quote.get("provider"),
        odds_as_of=(quote.get("as_of") or {}).get(market),
    )
    db_prediction.users.append(user)
    db.add(db_prediction)
    db.commit()
    db.refresh(db_prediction)
    _record_pick(db, bankroll)

    return PredictionResponse(
        id=db_prediction.id,
        game_id=db_prediction.game_id,
        game_name=db_prediction.game_name,
        sport=db_prediction.sport,
        prediction_type=db_prediction.prediction_type,
        pick=db_prediction.pick,
        confidence=db_prediction.confidence,
        play_type=db_prediction.play_type,
        wager_amount=db_prediction.wager_amount,
        payout_multiplier=db_prediction.payout_multiplier,
        game_start_time=str(db_prediction.game_start_time) if db_prediction.game_start_time else None,
        is_locked=db_prediction.is_locked,
        is_correct=db_prediction.is_correct,
        points_awarded=db_prediction.points_awarded,
        created_at=db_prediction.created_at.isoformat() if db_prediction.created_at else "",
        placed_live=True,
        odds_source=db_prediction.odds_source,
        odds_provider=db_prediction.odds_provider,
        odds_as_of=db_prediction.odds_as_of.isoformat() if db_prediction.odds_as_of else None,
    )


class LiveOddsResponse(BaseModel):
    game_id: str
    sport: str
    status: str  # available | not_offered | closed | failed
    provider: Optional[str] = None
    fetched_at: Optional[str] = None
    odds_source: Optional[str] = None
    home_ml_odds: Optional[int] = None
    away_ml_odds: Optional[int] = None
    spread: Optional[float] = None
    spread_home_odds: Optional[int] = None
    spread_away_odds: Optional[int] = None
    total: Optional[float] = None
    over_odds: Optional[int] = None
    under_odds: Optional[int] = None
    markets_off: list[str] = []


# (user id, sport, game id) -> naive UTC time of the last allowed display fetch
_live_odds_last_call: dict[tuple, datetime] = {}


async def _live_odds_response(db: Session, request: Request, sport: str, game_id: str) -> LiveOddsResponse:
    """Live odds for the bet panel (display only; Place enforces freshness on its own fetch)."""
    game_id = validate_game_id_or_raise(game_id)
    user = resolve_request_user(db, request)

    def failed() -> LiveOddsResponse:
        return LiveOddsResponse(game_id=game_id, sport=sport, status="failed")

    try:
        game = await _source_for(sport).get_game_summary(game_id, require_fresh=True)
    except HTTPException:
        raise
    except Exception:
        return failed()
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")
    phase = _game_phase(game)
    if phase == "pregame":
        raise _live_error(400, "not_live", "This game has not started.")
    if phase == "final":
        raise _live_refusal(400, "game_final")
    _live_kickoff_or_raise(game)

    now = _live_now()
    interval = timedelta(seconds=settings.live_refresh_min_interval_seconds)
    for stale_key in [k for k, t in _live_odds_last_call.items() if now - t > interval]:
        _live_odds_last_call.pop(stale_key, None)
    key = (user.id, sport, game_id)
    last = _live_odds_last_call.get(key)
    if last is not None and 0 <= (now - last).total_seconds() < interval.total_seconds():
        raise _live_refusal(429, "live_rate_limited")
    _live_odds_last_call[key] = now

    result = await live_quotes.get_live_quote(sport, game_id, game)
    if result.status == "failed":
        return failed()
    if result.status != "ok" or not result.quote:
        return LiveOddsResponse(game_id=game_id, sport=sport, status="not_offered")
    q = result.quote
    off = [m for m in live_odds.MARKETS if not live_odds.assert_market_open(q, m)]
    return LiveOddsResponse(
        game_id=game_id, sport=sport,
        status="closed" if len(off) == len(live_odds.MARKETS) else "available",
        provider=q.get("provider"), fetched_at=_iso_z(q.get("fetched_at")), odds_source=q.get("source"),
        home_ml_odds=q.get("home_ml_odds"), away_ml_odds=q.get("away_ml_odds"),
        spread=q.get("spread"), spread_home_odds=q.get("spread_home_odds"),
        spread_away_odds=q.get("spread_away_odds"),
        total=q.get("total"), over_odds=q.get("over_odds"), under_odds=q.get("under_odds"),
        markets_off=off,
    )


@app.get("/games/{game_id}/live-odds", response_model=LiveOddsResponse)
async def get_live_odds(game_id: str, request: Request, db: Session = Depends(get_db)):
    return await _live_odds_response(db, request, "nfl", game_id)


@app.get("/nba/games/{game_id}/live-odds", response_model=LiveOddsResponse)
async def get_nba_live_odds(game_id: str, request: Request, db: Session = Depends(get_db)):
    return await _live_odds_response(db, request, "nba", game_id)


@app.get("/mlb/games/{game_id}/live-odds", response_model=LiveOddsResponse)
async def get_mlb_live_odds(game_id: str, request: Request, db: Session = Depends(get_db)):
    return await _live_odds_response(db, request, "mlb", game_id)


def _odds_response(record) -> GameOddsResponse:
    return GameOddsResponse(
        game_id=record.game_id,
        sport=record.sport,
        home_ml_odds=record.home_ml_odds,
        away_ml_odds=record.away_ml_odds,
        home_ml_prob=record.home_ml_prob,
        away_ml_prob=record.away_ml_prob,
        spread=record.spread,
        spread_odds=record.spread_odds,
        spread_away_odds=record.spread_away_odds,
        total=record.total,
        over_odds=record.over_odds,
        under_odds=record.under_odds,
        source=record.source,
        fetched_at=record.fetched_at.isoformat() if record.fetched_at else None,
    )


async def _get_espn_odds_response(game_id: str, sport: str, *, force_refresh: bool = False) -> GameOddsResponse:
    if force_refresh:
        # Explicit refresh: bypass caches; an upstream failure is a 503, never a stale copy.
        try:
            odds_payload = await odds_data.fetch_espn_game_odds(game_id, sport, force_refresh=True)
        except Exception:
            logger.warning("odds refresh upstream failure for %s %s", sport, game_id, exc_info=True)
            raise HTTPException(status_code=503, detail="Fresh odds temporarily unavailable")
    else:
        odds_payload = await odds_data.fetch_espn_game_odds(game_id, sport)
    if not odds_payload:
        raise HTTPException(status_code=404, detail="Odds not available")
    return GameOddsResponse(
        game_id=game_id,
        sport=sport,
        home_ml_odds=odds_payload.get("home_ml_odds"),
        away_ml_odds=odds_payload.get("away_ml_odds"),
        home_ml_prob=odds_payload.get("home_ml_prob"),
        away_ml_prob=odds_payload.get("away_ml_prob"),
        spread=odds_payload.get("spread"),
        spread_odds=odds_payload.get("spread_odds"),
        spread_away_odds=odds_payload.get("spread_away_odds"),
        total=odds_payload.get("total"),
        over_odds=odds_payload.get("over_odds"),
        under_odds=odds_payload.get("under_odds"),
        source=odds_payload.get("source"),
        fetched_at=odds_payload.get("fetched_at"),
    )


ODDS_MAX_AGE = timedelta(hours=8)


def _odds_age_stale(fetched_at) -> bool:
    """True when an ISO fetched_at is older than ODDS_MAX_AGE (None or unparseable: not stale)."""
    if not fetched_at:
        return False
    try:
        ts = datetime.fromisoformat(str(fetched_at).replace("Z", "+00:00"))
    except ValueError:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - ts > ODDS_MAX_AGE


# Sports whose odds GET and pricing read the stored Odds API row first (D-30R-2). NBA stays on
# ESPN as before Phase 30: its refresh route never writes the stored row.
DB_FIRST_ODDS_SPORTS = frozenset({"nfl", "mlb"})


def _assert_odds_fresh(odds: "GameOddsResponse", sport: str) -> None:
    """Pricing only: refuse a stored price older than ODDS_MAX_AGE (8 hours) for NFL and MLB.
    NBA prices from ESPN and is never refused here (D-30R-2). The GET routes still show the
    old price with its updated time."""
    if sport in DB_FIRST_ODDS_SPORTS and _odds_age_stale(odds.fetched_at):
        raise HTTPException(
            status_code=400,
            detail={"code": "odds_stale", "message": "Odds are out of date. Refresh the odds and try again."},
        )


async def _get_game_odds_response(game_id: str, sport: str) -> tuple["GameOddsResponse", bool]:
    """DB-first odds for the GET odds routes and pick/parlay pricing (one source for both).

    Returns (response, from_db). Reads the stored Odds API row first; with no row it falls
    back to ESPN with today's error mapping (404 no odds, other upstream errors propagate to
    503). Not gated by live_fallback_enabled. The NFL advice form is an internal payload and
    is exempt from the X-Live-Source header.

    NFL and MLB only: NBA reads ESPN directly, as before Phase 30 (D-30R-2).
    """
    if sport not in DB_FIRST_ODDS_SPORTS:
        return await _get_espn_odds_response(game_id, sport), False

    from src.core.database import SessionLocal
    from src.data import db_substitutes

    def _read():
        session = SessionLocal()
        try:
            return db_substitutes.read_game_odds(session, game_id, sport)
        finally:
            session.close()

    row = await asyncio.to_thread(_read)
    if row is not None:
        return GameOddsResponse(
            game_id=game_id,
            sport=sport,
            home_ml_odds=row.get("home_ml_odds"),
            away_ml_odds=row.get("away_ml_odds"),
            home_ml_prob=row.get("home_ml_prob"),
            away_ml_prob=row.get("away_ml_prob"),
            spread=row.get("spread"),
            spread_odds=row.get("spread_odds"),
            spread_away_odds=row.get("spread_away_odds"),
            total=row.get("total"),
            over_odds=row.get("over_odds"),
            under_odds=row.get("under_odds"),
            source=row.get("source"),
            fetched_at=row.get("fetched_at"),
        ), True
    return await _get_espn_odds_response(game_id, sport), False


async def _odds_get_route(game_id: str, sport: str, response: Response) -> "GameOddsResponse":
    odds, from_db = await _get_game_odds_response(game_id, sport)
    if from_db:
        live_gateway.apply_provenance(response, live_gateway.LiveResult(
            body=odds.model_dump(), source="db",
            freshness=live_gateway.STALE if _odds_age_stale(odds.fetched_at) else live_gateway.FRESH,
        ))
    return odds


async def _placement_game(sport: str, game_id: str):
    """Game dict for pregame placement and odds refresh.

    NFL reads our nflverse data first. A game unknown to nflverse or lacking kickoff_utc
    (or any DB error) falls back to ESPN so the kickoff lock is never skipped. Other
    sports go straight to ESPN.
    """
    if sport == "nfl":
        def _read():
            from src.core.database import SessionLocal
            from src.data import db_substitutes
            session = SessionLocal()
            try:
                return db_substitutes.nfl_placement_game(session, game_id, datetime.utcnow())
            finally:
                session.close()
        try:
            found = await asyncio.to_thread(_read)
            if found is not None:
                return found
        except Exception as exc:
            logger.warning("placement DB read failed: %s", type(exc).__name__)
    return await _source_for(sport).get_game_summary(game_id)


async def _refresh_game_odds(
    game_id: str, sport: str, db: Session, *, explicit: bool = True, cache_only: bool = False
):
    """Fetch + store odds. `explicit=True` (user refresh routes) bypasses caches and 503s on failure;
    the advice path passes False and keeps ordinary cached reads. `cache_only=True` makes no
    Odds API request: a fresh cache hit is stored, otherwise the stored row is returned as is."""
    from src.models import GameOdds as DBGameOdds
    game = await _placement_game(sport, game_id)

    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    home_name = game.get("homeTeam", {}).get("name") or ""
    away_name = game.get("awayTeam", {}).get("name") or ""
    # Explicit refresh: bypass caches and never save a last-known-good copy as newly fetched.
    fetch_kwargs = {"start_time": game.get("startTime"), "force_refresh": explicit}
    if cache_only:
        fetch_kwargs["cache_only"] = True
    try:
        odds_payload = await odds_data.fetch_game_odds(home_name, away_name, sport, **fetch_kwargs)
    except Exception:
        logger.warning("odds refresh upstream failure for %s %s", sport, game_id, exc_info=True)
        raise HTTPException(status_code=503, detail="Fresh odds temporarily unavailable")

    record = db.query(DBGameOdds).filter(DBGameOdds.game_id == game_id, DBGameOdds.sport == sport).first()
    if not odds_payload and cache_only:
        if record is None:
            raise HTTPException(
                status_code=429, detail="Odds were refreshed recently. Try again in a few minutes."
            )
        return record
    if not odds_payload:
        raise HTTPException(status_code=404, detail="Odds not available")
    # A last-known-good (stale-tier) copy is never stored: re-stamping it would defeat the
    # odds_stale refusal. Keep the stored row unchanged instead.
    if odds_payload.get("is_stale"):
        if explicit or record is None:
            raise HTTPException(status_code=503, detail="Fresh odds temporarily unavailable")
        return record
    # fetched_at is the real upstream fetch time (a fresh cache hit can be minutes old).
    fetched_at = _parse_iso_datetime(odds_payload.get("fetched_at")) or datetime.now(timezone.utc).replace(tzinfo=None)
    if record is not None and record.fetched_at is not None:
        stored_at = _parse_iso_datetime(record.fetched_at)
        if stored_at is not None and stored_at > fetched_at:
            return record  # the stored row is newer than this payload
    if not record:
        record = DBGameOdds(game_id=game_id, sport=sport)
        db.add(record)

    record.home_ml_odds = odds_payload.get("home_ml_odds")
    record.away_ml_odds = odds_payload.get("away_ml_odds")
    record.home_ml_prob = odds_payload.get("home_ml_prob")
    record.away_ml_prob = odds_payload.get("away_ml_prob")
    record.spread = odds_payload.get("spread")
    record.spread_odds = odds_payload.get("spread_odds")
    record.spread_away_odds = odds_payload.get("spread_away_odds")
    record.total = odds_payload.get("total")
    record.over_odds = odds_payload.get("over_odds")
    record.under_odds = odds_payload.get("under_odds")
    record.source = odds_payload.get("source")
    record.fetched_at = fetched_at

    db.flush()
    record_game_odds_snapshot(db, record)
    db.commit()
    db.refresh(record)
    return record


def _replace_game_props(db: Session, sport: str, game_id: Optional[str], new_props: list) -> None:
    """Replace stored props for (sport[, game_id]) without breaking SGP legs.

    Rows referenced by sgp_picks are never deleted; when an incoming prop has the same
    (game, player, stat, line) only price and fetched_at are updated. Everything else
    follows the old delete-then-insert behaviour. Does NOT commit.
    """
    from src.models import PlayerProp, SGPPick
    q = db.query(PlayerProp).filter(PlayerProp.sport == sport)
    if game_id is not None:
        q = q.filter(PlayerProp.game_id == game_id)
    existing = q.all()
    referenced_ids = {
        pid for (pid,) in db.query(SGPPick.player_prop_id).distinct().all()
    }
    kept: dict[tuple, Any] = {}
    for row in existing:
        if row.id in referenced_ids:
            kept[(row.game_id, row.player_name, row.stat_type, row.line)] = row
        else:
            db.delete(row)
    db.flush()
    record_prop_snapshots(db, new_props)
    now = datetime.utcnow()
    for np_ in new_props:
        key = (np_.game_id, np_.player_name, np_.stat_type, np_.line)
        row = kept.get(key)
        if row is not None:
            if np_.price is not None:
                row.price = np_.price
            row.fetched_at = now
            continue
        db.add(np_)


def _props_from_payload(game_id: str, sport: str, props_payload: list) -> list:
    """Map Odds API player-prop items for one game to PlayerProp rows (not added to a session)."""
    from src.models import PlayerProp
    new_props = []
    for item in props_payload:
        line_val = item.get("line")
        if line_val is None or float(line_val) <= 0:
            continue
        new_props.append(PlayerProp(
            game_id=game_id,
            sport=sport,
            player_id=item.get("player_id") or item.get("player_name") or "unknown",
            player_name=item.get("player_name") or "Unknown",
            team=item.get("team") or "",
            stat_type=item.get("stat_type") or "",
            line=float(line_val),
            price=item.get("price"),
            source=item.get("source"),
        ))
    return new_props


async def _fetch_game_props_for_snapshot(sport: str, game_id: str) -> list:
    """Fetcher for the lab prop snapshot job: same fetch and mapping as the props refresh route.
    For NFL, team names and kickoff come from our schedule data (nflverse), not ESPN."""
    if not settings.odds_api_key:
        raise RuntimeError("no odds api key")  # never record an empty capture for a missing key
    game = await _placement_game(sport, game_id)
    if not game:
        raise ValueError("game summary unavailable")
    payload = await odds_data.fetch_player_props(
        game.get("homeTeam", {}).get("name") or "", game.get("awayTeam", {}).get("name") or "",
        sport, start_time=game.get("startTime"))
    return _props_from_payload(game_id, sport, payload or [])


async def _refresh_game_props(game_id: str, sport: str, db: Session):
    from src.models import PlayerProp
    game = await _placement_game(sport, game_id)

    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    home_name = game.get("homeTeam", {}).get("name") or ""
    away_name = game.get("awayTeam", {}).get("name") or ""
    props_payload = await odds_data.fetch_player_props(
        home_name, away_name, sport, start_time=game.get("startTime")
    )
    if not props_payload:
        raise HTTPException(status_code=404, detail="Player props not available")

    new_props = _props_from_payload(game_id, sport, props_payload)
    _replace_game_props(db, sport, game_id, new_props)
    db.commit()
    return db.query(PlayerProp).filter(PlayerProp.game_id == game_id, PlayerProp.sport == sport).all()


def _normalize_team_name(value: str) -> str:
    return (value or "").lower().replace(" ", "").replace("-", "").replace(".", "")


async def _refresh_all_props(sport: str, db: Session):
    from src.models import PlayerProp

    odds_props = await odds_data.fetch_all_player_props(sport)
    if not odds_props:
        raise HTTPException(status_code=404, detail="Player props not available")

    scoreboard = await _source_for(sport).get_scoreboard()

    game_map: dict[str, list[dict]] = {}
    for game in scoreboard.get("games", []):
        home = game.get("homeTeam", {}).get("name") or ""
        away = game.get("awayTeam", {}).get("name") or ""
        key = f"{_normalize_team_name(home)}::{_normalize_team_name(away)}"
        game_map.setdefault(key, []).append(
            {"id": game.get("id"), "startTime": game.get("startTime")}
        )

    new_props = []
    for item in odds_props:
        home = item.get("home_team") or ""
        away = item.get("away_team") or ""
        key = f"{_normalize_team_name(home)}::{_normalize_team_name(away)}"
        candidates = game_map.get(key) or []
        picked = odds_data.pick_nearest_start(
            candidates, item.get("commence_time"), key="startTime"
        ) if candidates else None
        game_id = picked.get("id") if picked else None
        if not game_id:
            event_id = item.get("event_id")
            if event_id:
                game_id = f"odds:{event_id}"
            else:
                continue
        line_val = item.get("line")
        if line_val is None or float(line_val) <= 0:
            continue
        new_props.append(PlayerProp(
            game_id=game_id,
            sport=sport,
            player_id=item.get("player_id") or item.get("player_name") or "unknown",
            player_name=item.get("player_name") or "Unknown",
            team=item.get("team") or "",
            stat_type=item.get("stat_type") or "",
            line=float(line_val),
            source=item.get("source"),
        ))
    _replace_game_props(db, sport, None, new_props)
    db.commit()
    return db.query(PlayerProp).filter(PlayerProp.sport == sport).all()


@app.get("/games/{game_id}/odds", response_model=GameOddsResponse)
async def get_game_odds(game_id: str, response: Response, db: Session = Depends(get_db)):
    """Get stored Odds API odds for an NFL game (ESPN only when no stored row)."""
    game_id = validate_game_id_or_raise(game_id)
    return await _odds_get_route(game_id, "nfl", response)


@app.post("/games/{game_id}/odds/refresh", response_model=GameOddsResponse, dependencies=[Depends(_require_signed_in)])
async def refresh_game_odds(game_id: str, db: Session = Depends(get_db)):
    """Fetch fresh odds for an NFL game (team names and kickoff from our schedule data)."""
    game_id = validate_game_id_or_raise(game_id)
    # The stored row is what the page and pricing read (plan 30-05), so a refresh must write it.
    # No spend (D-30R-1): a paid forced Odds API fetch at most once per game per 15 minutes;
    # other clicks make no Odds API request (fresh matchup cache or the stored row only).
    explicit = odds_data.claim_forced_refresh("nfl", game_id)
    record = await _refresh_game_odds(game_id, "nfl", db, explicit=explicit, cache_only=not explicit)
    return _odds_response(record)


@app.get("/nba/games/{game_id}/odds", response_model=GameOddsResponse)
async def get_nba_game_odds(game_id: str, response: Response, db: Session = Depends(get_db)):
    """Get ESPN odds for an NBA game (NBA stays on ESPN, D-30R-2)."""
    game_id = validate_game_id_or_raise(game_id)
    return await _odds_get_route(game_id, "nba", response)


@app.post("/nba/games/{game_id}/odds/refresh", response_model=GameOddsResponse, dependencies=[Depends(_require_signed_in)])
async def refresh_nba_game_odds(game_id: str, db: Session = Depends(get_db)):
    """Fetch ESPN odds for an NBA game."""
    game_id = validate_game_id_or_raise(game_id)
    return await _get_espn_odds_response(game_id, "nba", force_refresh=True)


def _props_with_espn_ids(db: Session, sport: str, props: list) -> list[PlayerPropResponse]:
    """Attach player_espn_id via ONE name-match query per request (not persisted)."""
    from src.data.player_queries import match_players_by_names
    # One current line per (game, player, stat): newest fetched_at, ties -> highest id.
    # Older rows stay in the DB (sgp_picks may reference them).
    newest: dict = {}
    for p in props:
        key = (p.game_id, p.player_name, p.stat_type)
        rank = (p.fetched_at or datetime.min, p.id or 0)
        if key not in newest or rank > newest[key][0]:
            newest[key] = (rank, p)
    keep = {id(v[1]) for v in newest.values()}
    props = [p for p in props if id(p) in keep]
    names = sorted({p.player_name for p in props if p.player_name})
    matches = match_players_by_names(db, sport, names) if names else {}
    out = []
    for p in props:
        item = PlayerPropResponse.model_validate(p)
        item.player_espn_id = matches.get(p.player_name)
        out.append(item)
    return out


@app.get("/games/{game_id}/props", response_model=list[PlayerPropResponse])
async def get_game_props(game_id: str, db: Session = Depends(get_db)):
    """Get stored player props for an NFL game."""
    game_id = validate_game_id_or_raise(game_id)
    from src.models import PlayerProp
    props = db.query(PlayerProp).filter(PlayerProp.game_id == game_id, PlayerProp.sport == "nfl").all()
    return _props_with_espn_ids(db, "nfl", props)


@app.get("/props", response_model=list[PlayerPropResponse])
async def get_all_props(game_id: Optional[str] = None, db: Session = Depends(get_db)):
    """Get all NFL player props, optionally filtered by game."""
    from src.models import PlayerProp
    query = db.query(PlayerProp).filter(PlayerProp.sport == "nfl")
    if game_id:
        query = query.filter(PlayerProp.game_id == game_id)
    return _props_with_espn_ids(db, "nfl", query.all())


@app.post("/games/{game_id}/props/refresh", response_model=list[PlayerPropResponse], dependencies=[Depends(_require_signed_in)])
async def refresh_game_props(game_id: str, db: Session = Depends(get_db)):
    """Fetch and store player props for an NFL game."""
    game_id = validate_game_id_or_raise(game_id)
    return await _refresh_game_props(game_id, "nfl", db)


@app.post("/props/refresh", response_model=list[PlayerPropResponse], dependencies=[Depends(_require_signed_in)])
async def refresh_all_props(db: Session = Depends(get_db)):
    """Fetch and store player props for all NFL games."""
    return await _refresh_all_props("nfl", db)


# Development-only: see _require_development (admin line rewrites are not enabled in production).
@app.post("/games/{game_id}/props", response_model=list[PlayerPropResponse], dependencies=[Depends(_require_development)])
async def upsert_game_props(game_id: str, props: list[PlayerPropCreate], db: Session = Depends(get_db)):
    """Replace player props for an NFL game."""
    game_id = validate_game_id_or_raise(game_id)
    from src.models import PlayerProp
    new_props = []
    for item in props:
        new_props.append(PlayerProp(
            game_id=game_id,
            sport="nfl",
            player_id=item.player_id,
            player_name=item.player_name,
            team=item.team,
            stat_type=item.stat_type,
            line=item.line,
            source=item.source,
        ))
    _replace_game_props(db, "nfl", game_id, new_props)
    db.commit()
    return db.query(PlayerProp).filter(PlayerProp.game_id == game_id, PlayerProp.sport == "nfl").all()


@app.get("/nba/games/{game_id}/props", response_model=list[PlayerPropResponse])
async def get_nba_game_props(game_id: str, db: Session = Depends(get_db)):
    """Get stored player props for an NBA game."""
    game_id = validate_game_id_or_raise(game_id)
    from src.models import PlayerProp
    props = db.query(PlayerProp).filter(PlayerProp.game_id == game_id, PlayerProp.sport == "nba").all()
    return _props_with_espn_ids(db, "nba", props)


@app.get("/nba/props", response_model=list[PlayerPropResponse])
async def get_all_nba_props(game_id: Optional[str] = None, db: Session = Depends(get_db)):
    """Get all NBA player props, optionally filtered by game."""
    from src.models import PlayerProp
    query = db.query(PlayerProp).filter(PlayerProp.sport == "nba")
    if game_id:
        query = query.filter(PlayerProp.game_id == game_id)
    return _props_with_espn_ids(db, "nba", query.all())


@app.post("/nba/games/{game_id}/props/refresh", response_model=list[PlayerPropResponse], dependencies=[Depends(_require_signed_in)])
async def refresh_nba_game_props(game_id: str, db: Session = Depends(get_db)):
    """Fetch and store player props for an NBA game."""
    game_id = validate_game_id_or_raise(game_id)
    return await _refresh_game_props(game_id, "nba", db)


@app.post("/nba/props/refresh", response_model=list[PlayerPropResponse], dependencies=[Depends(_require_signed_in)])
async def refresh_all_nba_props(db: Session = Depends(get_db)):
    """Fetch and store player props for all NBA games."""
    return await _refresh_all_props("nba", db)


# Development-only: see _require_development (admin line rewrites are not enabled in production).
@app.post("/nba/games/{game_id}/props", response_model=list[PlayerPropResponse], dependencies=[Depends(_require_development)])
async def upsert_nba_game_props(game_id: str, props: list[PlayerPropCreate], db: Session = Depends(get_db)):
    """Replace player props for an NBA game."""
    game_id = validate_game_id_or_raise(game_id)
    from src.models import PlayerProp
    new_props = []
    for item in props:
        new_props.append(PlayerProp(
            game_id=game_id,
            sport="nba",
            player_id=item.player_id,
            player_name=item.player_name,
            team=item.team,
            stat_type=item.stat_type,
            line=item.line,
            source=item.source,
        ))
    _replace_game_props(db, "nba", game_id, new_props)
    db.commit()
    return db.query(PlayerProp).filter(PlayerProp.game_id == game_id, PlayerProp.sport == "nba").all()


# MLB Endpoints
@app.get("/mlb/games", response_model=GamesResponse)
async def get_mlb_games(response: Response):
    """Get all MLB games for the current day with scores and status."""
    live = await _cached_live(mlb_scoreboard_cache, "scoreboard", live_gateway.for_sport("mlb").scoreboard)
    live_gateway.apply_provenance(response, live)
    return live.body


@app.get("/mlb/games/live", response_model=GamesResponse)
async def get_live_mlb_games(response: Response):
    """Get only MLB games that are currently in progress."""
    live = await _cached_live(mlb_scoreboard_cache, "scoreboard", live_gateway.for_sport("mlb").scoreboard)
    live_gateway.apply_provenance(response, live)
    result = copy.deepcopy(live.body)
    result["games"] = [g for g in result["games"] if g["isLive"]]
    return result


@app.get("/mlb/games/{game_id}", response_model=GameDetail)
async def get_mlb_game_detail(game_id: str, response: Response):
    """Get detailed info for a specific MLB game."""
    game_id = validate_game_id_or_raise(game_id)
    live = await _cached_live(mlb_game_cache, game_id, lambda: live_gateway.for_sport("mlb").summary(game_id))
    live_gateway.apply_provenance(response, live)
    return live.body


@app.get("/mlb/games/{game_id}/plays", response_model=PlaysResponse)
async def get_mlb_game_plays(
    game_id: str,
    response: Response,
    limit: int = Query(50, ge=1, le=500, description="Number of plays to return"),
    offset: int = Query(0, ge=0, description="Number of plays to skip"),
):
    """Get play-by-play data for a specific MLB game with pagination."""
    game_id = validate_game_id_or_raise(game_id)
    live = await live_gateway.for_sport("mlb").plays(game_id, limit=limit, offset=offset)
    live_gateway.apply_provenance(response, live)
    return live.body


@app.get("/mlb/games/{game_id}/boxscore", response_model=BoxScoreResponse)
async def get_mlb_game_boxscore(game_id: str, response: Response):
    """Get full MLB box score with player and team statistics."""
    game_id = validate_game_id_or_raise(game_id)
    live = await live_gateway.for_sport("mlb").boxscore(game_id)
    live_gateway.apply_provenance(response, live)
    return live.body


@app.get("/mlb/games/{game_id}/stream")
async def stream_mlb_game(game_id: str):
    """SSE stream of full MLB GameDetail snapshots (events: update, end, upstream_error)."""
    game_id = validate_game_id_or_raise(game_id)
    return EventSourceResponse(stream_hub.subscribe(
        ("game", "mlb", game_id), lambda: _sse_game_stream(_GatewaySSESource("mlb"), game_id)))


@app.get("/mlb/news", response_model=NewsResponse)
async def get_mlb_news(team: Optional[str] = None):
    """Get MLB news, optionally filtered by team name."""
    if team:
        team = validate_team_name_or_raise(team)
    if "news" in mlb_news_cache and not team:
        return mlb_news_cache["news"]
    result = await mlb_data.get_news(team_filter=team)
    if not team:
        mlb_news_cache["news"] = result
    return result


@app.get("/mlb/games/{game_id}/odds", response_model=GameOddsResponse)
async def get_mlb_game_odds(game_id: str, response: Response, db: Session = Depends(get_db)):
    """Get stored Odds API odds for an MLB game (ESPN only when no stored row)."""
    game_id = validate_game_id_or_raise(game_id)
    return await _odds_get_route(game_id, "mlb", response)


@app.post("/mlb/games/{game_id}/odds/refresh", response_model=GameOddsResponse, dependencies=[Depends(_require_signed_in)])
async def refresh_mlb_game_odds(game_id: str, db: Session = Depends(get_db)):
    """Fetch The Odds API odds for an MLB game (start time disambiguates doubleheaders)."""
    game_id = validate_game_id_or_raise(game_id)
    record = await _refresh_game_odds(game_id, "mlb", db)
    return _odds_response(record)


@app.get("/mlb/games/{game_id}/props", response_model=list[PlayerPropResponse])
async def get_mlb_game_props(game_id: str, db: Session = Depends(get_db)):
    """Get stored player props for an MLB game."""
    game_id = validate_game_id_or_raise(game_id)
    from src.models import PlayerProp
    props = db.query(PlayerProp).filter(PlayerProp.game_id == game_id, PlayerProp.sport == "mlb").all()
    return _props_with_espn_ids(db, "mlb", props)


@app.get("/mlb/props", response_model=list[PlayerPropResponse])
async def get_all_mlb_props(game_id: Optional[str] = None, db: Session = Depends(get_db)):
    """Get all MLB player props, optionally filtered by game."""
    from src.models import PlayerProp
    query = db.query(PlayerProp).filter(PlayerProp.sport == "mlb")
    if game_id:
        query = query.filter(PlayerProp.game_id == game_id)
    return _props_with_espn_ids(db, "mlb", query.all())


@app.post("/mlb/games/{game_id}/props/refresh", response_model=list[PlayerPropResponse], dependencies=[Depends(_require_signed_in)])
async def refresh_mlb_game_props(game_id: str, db: Session = Depends(get_db)):
    """Fetch and store player props for an MLB game."""
    game_id = validate_game_id_or_raise(game_id)
    props = await _refresh_game_props(game_id, "mlb", db)
    return _props_with_espn_ids(db, "mlb", props)


@app.post("/mlb/props/refresh", response_model=list[PlayerPropResponse], dependencies=[Depends(_require_signed_in)])
async def refresh_all_mlb_props(db: Session = Depends(get_db)):
    """Fetch and store player props for all MLB games."""
    props = await _refresh_all_props("mlb", db)
    return _props_with_espn_ids(db, "mlb", props)


# Development-only: see _require_development (admin line rewrites are not enabled in production).
@app.post("/mlb/games/{game_id}/props", response_model=list[PlayerPropResponse], dependencies=[Depends(_require_development)])
async def upsert_mlb_game_props(game_id: str, props: list[PlayerPropCreate], db: Session = Depends(get_db)):
    """Replace player props for an MLB game."""
    game_id = validate_game_id_or_raise(game_id)
    from src.models import PlayerProp
    new_props = []
    for item in props:
        new_props.append(PlayerProp(
            game_id=game_id,
            sport="mlb",
            player_id=item.player_id,
            player_name=item.player_name,
            team=item.team,
            stat_type=item.stat_type,
            line=item.line,
            source=item.source,
        ))
    _replace_game_props(db, "mlb", game_id, new_props)
    db.commit()
    stored = db.query(PlayerProp).filter(PlayerProp.game_id == game_id, PlayerProp.sport == "mlb").all()
    return _props_with_espn_ids(db, "mlb", stored)


@app.get("/mlb/games/{game_id}/predictions")
async def get_mlb_game_predictions(game_id: str, db: Session = Depends(get_db)):
    """Get all MLB predictions for a specific game."""
    game_id = validate_game_id_or_raise(game_id)

    from src.models import Prediction
    predictions = db.query(Prediction).filter(
        Prediction.game_id == game_id,
        Prediction.sport == "mlb",
    ).all()

    result = []
    for pred in predictions:
        user = pred.users[0] if pred.users else None
        result.append({
            "prediction_id": pred.id,
            "game_id": pred.game_id,
            "username": public_display_name(user),
            "pick": pred.pick,
            "confidence": pred.confidence,
            "created_at": pred.created_at.isoformat() if pred.created_at else "",
        })

    return {"game_id": game_id, "predictions": result}


@app.post("/games/{game_id}/sgp", response_model=PredictionResponse)
async def create_sgp_prediction(
    game_id: str,
    payload: SGPPredictionCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    """Create a Single Game Parlay prediction for an NFL game."""
    game_id = validate_game_id_or_raise(game_id)

    _validate_sgp_payload(payload)
    user = _resolve_sgp_user(db, request)

    game = await _placement_game("nfl", game_id)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    _assert_game_not_started(game)
    return _create_sgp_parlay(db, "nfl", game, game_id, payload, user)


@app.post("/nba/games/{game_id}/sgp", response_model=PredictionResponse)
async def create_nba_sgp_prediction(
    game_id: str,
    payload: SGPPredictionCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    """Create a Single Game Parlay prediction for an NBA game."""
    game_id = validate_game_id_or_raise(game_id)

    _validate_sgp_payload(payload)
    user = _resolve_sgp_user(db, request)

    game = await nba_data.get_game_summary(game_id)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    _assert_game_not_started(game)
    return _create_sgp_parlay(db, "nba", game, game_id, payload, user)


# Predictions Endpoints
@app.post("/games/{game_id}/predict", response_model=PredictionResponse)
async def create_prediction(
    game_id: str,
    prediction: PredictionCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    """Create a new prediction for a game."""
    game_id = validate_game_id_or_raise(game_id)

    user = resolve_request_user(db, request)
    if prediction.placement == "live":
        return await _place_live_straight(db, user, "nfl", game_id, prediction)

    from src.models import Prediction

    # Get game info
    game = await _placement_game("nfl", game_id)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    _placement_guard(game, prediction)
    _assert_game_not_started(game)
    # Price from the current odds the slip shows; 409 (nothing placed) if they moved.
    odds, cur_odds = await _price_pregame_straight(game_id, "nfl", game, prediction)
    bankroll = _enforce_bankroll_or_raise(db, user)

    # Create prediction
    db_prediction = Prediction(
        game_id=game_id,
        sport="nfl",
        game_name=clip(game.get("name", ""), COLUMN_LIMITS["predictions.game_name"]),
        prediction_type=prediction.prediction_type,
        pick=prediction.pick,
        confidence=prediction.confidence,
        play_type=prediction.play_type,
        wager_amount=prediction.wager_amount or 100.0,
        payout_multiplier=american_to_payout_multiplier(cur_odds),
        game_start_time=_as_naive_utc(game.get("startTime")),
        line_spread=odds.get("spread"),
        line_total=odds.get("total"),
        is_locked=False,
    )
    db_prediction.users.append(user)
    db.add(db_prediction)
    db.commit()
    db.refresh(db_prediction)
    _record_pick(db, bankroll)
    
    return PredictionResponse(
        id=db_prediction.id,
        game_id=db_prediction.game_id,
        game_name=db_prediction.game_name,
        prediction_type=db_prediction.prediction_type,
        pick=db_prediction.pick,
        confidence=db_prediction.confidence,
        play_type=db_prediction.play_type,
        wager_amount=db_prediction.wager_amount,
        payout_multiplier=db_prediction.payout_multiplier,
        game_start_time=str(db_prediction.game_start_time) if db_prediction.game_start_time else None,
        is_locked=db_prediction.is_locked,
        is_correct=db_prediction.is_correct,
        points_awarded=db_prediction.points_awarded,
        created_at=db_prediction.created_at.isoformat() if db_prediction.created_at else "",
    )


@app.get("/games/{game_id}/predictions")
async def get_game_predictions(game_id: str, db: Session = Depends(get_db)):
    """Get all predictions for a specific game."""
    game_id = validate_game_id_or_raise(game_id)
    
    from src.models import Prediction
    predictions = db.query(Prediction).filter(
        Prediction.game_id == game_id,
        Prediction.sport == "nfl",
    ).all()
    
    result = []
    for pred in predictions:
        user = pred.users[0] if pred.users else None
        result.append({
            "prediction_id": pred.id,
            "game_id": pred.game_id,
            "username": public_display_name(user),
            "pick": pred.pick,
            "confidence": pred.confidence,
            "created_at": pred.created_at.isoformat() if pred.created_at else "",
        })
    
    return {"game_id": game_id, "predictions": result}


@app.get("/my-predictions", response_model=UserPredictionsResponse)
async def get_my_predictions(
    request: Request,
    game_id: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Get current user's prediction history across all sports (newest first).
    Optional `game_id` narrows to a single game."""
    user = resolve_request_user(db, request)
    
    from src.models import Prediction, user_predictions
    query = (
        db.query(Prediction)
        .join(user_predictions, Prediction.id == user_predictions.c.prediction_id)
        .filter(user_predictions.c.user_id == user.id)
    )
    if game_id:
        query = query.filter(Prediction.game_id == game_id)
    predictions = (
        query.options(selectinload(Prediction.sgp_picks), selectinload(Prediction.parlay_legs))
        .order_by(Prediction.created_at.desc(), Prediction.id.desc())
        .all()
    )
    total_points = sum(p.points_awarded for p in predictions)
    correct = sum(1 for p in predictions if p.is_correct)
    accuracy = (correct / len(predictions) * 100) if predictions else 0.0
    
    live = await _live_sgp_values(predictions)
    live_parlay = await _live_parlay_state(predictions)
    prediction_responses = [
        PredictionResponse(
            id=p.id,
            game_id=p.game_id,
            game_name=p.game_name,
            sport=p.sport,
            prediction_type=p.prediction_type,
            pick=p.pick,
            confidence=p.confidence,
            play_type=p.play_type,
            wager_amount=p.wager_amount,
            payout_multiplier=p.payout_multiplier,
            game_start_time=str(p.game_start_time) if p.game_start_time else None,
            is_locked=p.is_locked,
            is_correct=p.is_correct,
            points_awarded=p.points_awarded,
            created_at=p.created_at.isoformat() if p.created_at else "",
            placed_live=p.placed_live, odds_source=p.odds_source, odds_provider=p.odds_provider,
            odds_as_of=p.odds_as_of.isoformat() if p.odds_as_of else None,
            **_sgp_fields(db, p, live.get(p.id)),
            **_parlay_fields(p, live_parlay),
        )
        for p in predictions
    ]
    
    return UserPredictionsResponse(
        predictions=prediction_responses,
        total_points=total_points,
        accuracy=accuracy
    )


# NBA Predictions Endpoints
@app.post("/nba/games/{game_id}/predict", response_model=PredictionResponse)
async def create_nba_prediction(
    game_id: str,
    prediction: PredictionCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    """Create a new NBA prediction for a game."""
    game_id = validate_game_id_or_raise(game_id)

    user = resolve_request_user(db, request)
    if prediction.placement == "live":
        return await _place_live_straight(db, user, "nba", game_id, prediction)

    from src.models import Prediction

    game = await nba_data.get_game_summary(game_id)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    _placement_guard(game, prediction)
    _assert_game_not_started(game)
    odds, cur_odds = await _price_pregame_straight(game_id, "nba", game, prediction)
    bankroll = _enforce_bankroll_or_raise(db, user)

    db_prediction = Prediction(
        game_id=game_id,
        sport="nba",
        game_name=clip(game.get("name", ""), COLUMN_LIMITS["predictions.game_name"]),
        prediction_type=prediction.prediction_type,
        pick=prediction.pick,
        confidence=prediction.confidence,
        play_type=prediction.play_type,
        wager_amount=prediction.wager_amount or 100.0,
        payout_multiplier=american_to_payout_multiplier(cur_odds),
        game_start_time=_as_naive_utc(game.get("startTime")),
        line_spread=odds.get("spread"),
        line_total=odds.get("total"),
        is_locked=False,
    )
    db_prediction.users.append(user)
    db.add(db_prediction)
    db.commit()
    db.refresh(db_prediction)
    _record_pick(db, bankroll)

    return PredictionResponse(
        id=db_prediction.id,
        game_id=db_prediction.game_id,
        game_name=db_prediction.game_name,
        prediction_type=db_prediction.prediction_type,
        pick=db_prediction.pick,
        confidence=db_prediction.confidence,
        play_type=db_prediction.play_type,
        wager_amount=db_prediction.wager_amount,
        payout_multiplier=db_prediction.payout_multiplier,
        game_start_time=str(db_prediction.game_start_time) if db_prediction.game_start_time else None,
        is_locked=db_prediction.is_locked,
        is_correct=db_prediction.is_correct,
        points_awarded=db_prediction.points_awarded,
        created_at=db_prediction.created_at.isoformat() if db_prediction.created_at else "",
    )


# MLB Predictions Endpoints
@app.post("/mlb/games/{game_id}/predict", response_model=PredictionResponse)
async def create_mlb_prediction(
    game_id: str,
    prediction: PredictionCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    """Create a new MLB prediction for a game."""
    game_id = validate_game_id_or_raise(game_id)

    user = resolve_request_user(db, request)
    if prediction.placement == "live":
        return await _place_live_straight(db, user, "mlb", game_id, prediction)

    from src.models import Prediction

    game = await mlb_data.get_game_summary(game_id)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    _assert_pickable(game, "mlb")
    _placement_guard(game, prediction)
    _assert_game_not_started(game)
    odds, cur_odds = await _price_pregame_straight(game_id, "mlb", game, prediction)
    bankroll = _enforce_bankroll_or_raise(db, user)

    db_prediction = Prediction(
        game_id=game_id,
        sport="mlb",
        game_name=clip(game.get("name", ""), COLUMN_LIMITS["predictions.game_name"]),
        prediction_type=prediction.prediction_type,
        pick=prediction.pick,
        confidence=prediction.confidence,
        play_type=prediction.play_type,
        wager_amount=prediction.wager_amount or 100.0,
        payout_multiplier=american_to_payout_multiplier(cur_odds),
        game_start_time=_as_naive_utc(game.get("startTime")),
        line_spread=odds.get("spread"),
        line_total=odds.get("total"),
        is_locked=False,
    )
    db_prediction.users.append(user)
    db.add(db_prediction)
    db.commit()
    db.refresh(db_prediction)
    _record_pick(db, bankroll)

    return PredictionResponse(
        id=db_prediction.id,
        game_id=db_prediction.game_id,
        game_name=db_prediction.game_name,
        prediction_type=db_prediction.prediction_type,
        pick=db_prediction.pick,
        confidence=db_prediction.confidence,
        play_type=db_prediction.play_type,
        wager_amount=db_prediction.wager_amount,
        payout_multiplier=db_prediction.payout_multiplier,
        game_start_time=str(db_prediction.game_start_time) if db_prediction.game_start_time else None,
        is_locked=db_prediction.is_locked,
        is_correct=db_prediction.is_correct,
        points_awarded=db_prediction.points_awarded,
        created_at=db_prediction.created_at.isoformat() if db_prediction.created_at else "",
    )


@app.post("/mlb/games/{game_id}/sgp", response_model=PredictionResponse)
async def create_mlb_sgp_prediction(
    game_id: str,
    payload: SGPPredictionCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    """Create a Single Game Parlay prediction for an MLB game."""
    game_id = validate_game_id_or_raise(game_id)

    _validate_sgp_payload(payload)
    user = _resolve_sgp_user(db, request)

    game = await mlb_data.get_game_summary(game_id)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    _assert_pickable(game, "mlb")
    _assert_game_not_started(game)
    return _create_sgp_parlay(db, "mlb", game, game_id, payload, user)


@app.get("/nba/games/{game_id}/predictions")
async def get_nba_game_predictions(game_id: str, db: Session = Depends(get_db)):
    """Get all NBA predictions for a specific game."""
    game_id = validate_game_id_or_raise(game_id)

    from src.models import Prediction
    predictions = db.query(Prediction).filter(
        Prediction.game_id == game_id,
        Prediction.sport == "nba",
    ).all()

    result = []
    for pred in predictions:
        user = pred.users[0] if pred.users else None
        result.append({
            "prediction_id": pred.id,
            "game_id": pred.game_id,
            "username": public_display_name(user),
            "pick": pred.pick,
            "confidence": pred.confidence,
            "created_at": pred.created_at.isoformat() if pred.created_at else "",
        })

    return {"game_id": game_id, "predictions": result}


@app.get("/nba/my-predictions", response_model=UserPredictionsResponse)
async def get_my_nba_predictions(
    request: Request,
    db: Session = Depends(get_db),
):
    """Get current user's NBA prediction history."""
    user = resolve_request_user(db, request)

    from src.models import Prediction, user_predictions
    predictions = (
        db.query(Prediction)
        .join(user_predictions, Prediction.id == user_predictions.c.prediction_id)
        .filter(user_predictions.c.user_id == user.id, Prediction.sport == "nba")
        .options(selectinload(Prediction.sgp_picks), selectinload(Prediction.parlay_legs))
        .all()
    )
    total_points = sum(p.points_awarded for p in predictions)
    correct = sum(1 for p in predictions if p.is_correct)
    accuracy = (correct / len(predictions) * 100) if predictions else 0.0

    live = await _live_sgp_values(predictions)
    live_parlay = await _live_parlay_state(predictions)
    prediction_responses = [
        PredictionResponse(
            id=p.id,
            game_id=p.game_id,
            game_name=p.game_name,
            prediction_type=p.prediction_type,
            pick=p.pick,
            confidence=p.confidence,
            play_type=p.play_type,
            wager_amount=p.wager_amount,
            payout_multiplier=p.payout_multiplier,
            game_start_time=str(p.game_start_time) if p.game_start_time else None,
            is_locked=p.is_locked,
            is_correct=p.is_correct,
            points_awarded=p.points_awarded,
            created_at=p.created_at.isoformat() if p.created_at else "",
            **_sgp_fields(db, p, live.get(p.id)),
            **_parlay_fields(p, live_parlay),
        )
        for p in predictions
    ]

    return UserPredictionsResponse(
        predictions=prediction_responses,
        total_points=total_points,
        accuracy=accuracy
    )


# ---------------------------------------------------------------------------
# LLM Advice Endpoints
# ---------------------------------------------------------------------------

def _parse_iso_datetime(value: Optional[object]) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo:
            return parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    except ValueError:
        return None


def _build_data_status(
    now: datetime,
    odds_fetched_at: Optional[datetime],
    form_updated_at: Optional[datetime],
    availability_updated_at: Optional[datetime],
    has_form: bool,
    has_availability: bool,
    has_odds: bool,
) -> dict:
    missing_fields: list[str] = []
    if not has_form:
        missing_fields.append("form")
    if not has_availability:
        missing_fields.append("availability")
    if not has_odds:
        missing_fields.append("odds")

    timestamps = [t for t in (odds_fetched_at, form_updated_at, availability_updated_at) if t]
    last_updated = max(timestamps) if timestamps else None
    stale_cutoff = now - timedelta(seconds=settings.advice_data_stale_seconds)
    stale = last_updated is None or last_updated < stale_cutoff

    return {
        "last_updated": last_updated.isoformat() if last_updated else None,
        "stale": stale,
        "missing_fields": missing_fields,
    }

async def _get_advice_for_game(
    game_id: str,
    sport: str,
    body: AdviceRequest,
    game_fn,
    db: Session,
    user_id: Optional[int] = None,
) -> AdviceResponse:
    """Shared logic for NFL and NBA advice endpoints (DB/cache-only, zero external odds/ESPN spend)."""
    from src.models import GameOdds, LLMAdviceCache

    pick_key = body.pick.upper()

    # Check cache
    now = datetime.utcnow()
    cached = (
        db.query(LLMAdviceCache)
        .filter(
            LLMAdviceCache.game_id == game_id,
            LLMAdviceCache.sport == sport,
            LLMAdviceCache.prediction_type == body.prediction_type,
            LLMAdviceCache.pick == pick_key,
            LLMAdviceCache.expires_at > now,
        )
        .first()
    )
    if cached:
        payload = json.loads(cached.payload_json) if cached.payload_json else {}
        user_pick = payload.get("user_pick", {})
        data_status = payload.get("data_status")
        if not data_status:
            data_status = _build_data_status(
                now=now,
                odds_fetched_at=None,
                form_updated_at=None,
                availability_updated_at=None,
                has_form=bool(payload.get("form")),
                has_availability=bool(payload.get("availability")),
                has_odds=payload.get("odds") is not None,
            )
        return AdviceResponse(
            advice=cached.advice,
            cached=True,
            pick=body.pick,
            prediction_type=body.prediction_type,
            odds=user_pick.get("odds"),
            to_win=user_pick.get("to_win"),
            data_status=data_status,
        )

    # The engine kills sessions idle in a transaction for 60s: end the read transaction
    # before each await below instead of holding it across them.
    db.rollback()

    # Read DB/cached game summary (never triggers live ESPN or Odds API calls)
    try:
        game = await game_fn(game_id)
    except Exception:
        game = None
    if not game:
        game = {"id": game_id}

    # Fetch stored odds — prefer odds passed from the UI, then DB. Never spend Odds API credits here.
    if body.odds:
        from types import SimpleNamespace
        odds_record = SimpleNamespace(**body.odds)
    else:
        odds_record = db.query(GameOdds).filter(
            GameOdds.game_id == game_id,
            GameOdds.sport == sport,
        ).first()
    odds_fetched_at = _parse_iso_datetime(getattr(odds_record, "fetched_at", None)) if odds_record else None
    odds_stale_cutoff = now - timedelta(seconds=settings.advice_odds_stale_seconds)
    odds_stale = odds_fetched_at is not None and odds_fetched_at < odds_stale_cutoff

    # Fetch team form concurrently (DB/cache-only: never trigger live ESPN fetches on advice)
    home_team = game.get("homeTeam") or {}
    away_team = game.get("awayTeam") or {}
    home_id = home_team.get("id")
    away_id = away_team.get("id")

    async def _empty_form_coro():
        return {}

    def _call_cache_only(fn, tid: str):
        if "cache_only" in inspect.signature(fn).parameters:
            return fn(tid, sport, cache_only=True)
        return fn(tid, sport)

    db.rollback()  # no transaction open across the form/roster reads
    home_form, away_form, home_roster, away_roster = await asyncio.gather(
        _call_cache_only(fetch_team_form, home_id) if home_id else _empty_form_coro(),
        _call_cache_only(fetch_team_form, away_id) if away_id else _empty_form_coro(),
        _call_cache_only(fetch_team_roster_summary, home_id) if home_id else _empty_form_coro(),
        _call_cache_only(fetch_team_roster_summary, away_id) if away_id else _empty_form_coro(),
    )

    if isinstance(home_roster, dict):
        home_roster["team_abbr"] = home_team.get("abbreviation")
    if isinstance(away_roster, dict):
        away_roster["team_abbr"] = away_team.get("abbreviation")

    availability = {
        "home": home_roster if isinstance(home_roster, dict) else {},
        "away": away_roster if isinstance(away_roster, dict) else {},
    }

    has_form = (
        bool(home_form)
        and bool(away_form)
        and home_form.get("last5") not in ("N/A", None)
        and away_form.get("last5") not in ("N/A", None)
    )
    has_availability = bool(availability["home"]) and bool(availability["away"]) and bool(availability["home"].get("key_players"))
    has_odds = odds_record is not None

    form_times = []
    for form in (home_form, away_form):
        if isinstance(form, dict):
            parsed = _parse_iso_datetime(form.get("last_updated"))
            if parsed:
                form_times.append(parsed)
    form_updated_at = max(form_times) if form_times else None
    availability_times = []
    for team_key in ("home", "away"):
        team_last = availability.get(team_key, {}).get("last_updated")
        parsed = _parse_iso_datetime(team_last)
        if parsed:
            availability_times.append(parsed)
    availability_updated_at = max(availability_times) if availability_times else None

    data_status = _build_data_status(
        now=now,
        odds_fetched_at=odds_fetched_at,
        form_updated_at=form_updated_at,
        availability_updated_at=availability_updated_at,
        has_form=has_form,
        has_availability=has_availability,
        has_odds=has_odds,
    )
    if odds_stale:
        data_status["odds_stale"] = True

    # Build compact payload
    payload = build_matchup_payload(
        game=game,
        odds=odds_record,
        home_form=home_form,
        away_form=away_form,
        availability=availability,
        data_status=data_status,
        prediction_type=body.prediction_type,
        pick=body.pick,
        wager_amount=body.wager_amount,
        sport=sport,
    )

    payload["payload_size_bytes"] = 0
    payload_json = json.dumps(payload, separators=(",", ":"))
    payload["payload_size_bytes"] = len(payload_json.encode("utf-8"))
    payload_json = json.dumps(payload, separators=(",", ":"))

    if user_id is not None:
        from src.api.analyst import reserve_llm_budget
        await reserve_llm_budget(user_id)

    # Release the connection's transaction first; the cache write below starts a fresh, short one.
    db.rollback()
    if resolve_provider() == "gemini":
        try:
            advice_text, _ = await generate_legacy_advice(payload)
        except Exception as exc:
            from src.api.analyst import _translate_llm_error
            raise _translate_llm_error(exc) from None
    else:
        advice_text = await asyncio.to_thread(
            get_advice, payload, settings.ollama_base_url, settings.ollama_model
        )

    # Only cache when odds are present so stale null-odds responses aren't served
    if payload.get("odds") is None:
        user_pick = payload.get("user_pick", {})
        return AdviceResponse(
            advice=advice_text,
            cached=False,
            pick=body.pick,
            prediction_type=body.prediction_type,
            odds=user_pick.get("odds"),
            to_win=user_pick.get("to_win"),
            data_status=data_status,
        )

    # Cache result
    expires = now + timedelta(seconds=settings.llm_advice_cache_ttl_seconds)
    cache_row = LLMAdviceCache(
        game_id=game_id,
        sport=sport,
        prediction_type=body.prediction_type,
        pick=pick_key,
        advice=clip(advice_text, COLUMN_LIMITS["llm_advice_cache.advice"]),
        payload_json=payload_json,
        created_at=now,
        expires_at=expires,
    )
    db.add(cache_row)
    db.commit()

    user_pick = payload.get("user_pick", {})
    return AdviceResponse(
        advice=advice_text,
        cached=False,
        pick=body.pick,
        prediction_type=body.prediction_type,
        odds=user_pick.get("odds"),
        to_win=user_pick.get("to_win"),
        data_status=data_status,
    )


async def _db_only_advice_game(sport: str, game_id: str) -> Optional[dict]:
    """Read game header strictly from DB or stale memory cache (never live ESPN)."""
    if sport == "nfl":
        def _read_nfl():
            from src.core.database import SessionLocal
            from src.data import db_substitutes
            session = SessionLocal()
            try:
                return db_substitutes.nfl_summary(session, game_id, datetime.utcnow())
            finally:
                session.close()
        try:
            found = await asyncio.to_thread(_read_nfl)
            if found is not None:
                return found
        except Exception as exc:
            logger.warning("NFL DB advice read failed: %s", type(exc).__name__)
    else:
        def _read_game_row():
            from src.core.database import SessionLocal
            from src.models import Game
            from src.nba_analytics.teams import TEAM_INFO as NBA_TEAM_INFO
            session = SessionLocal()
            try:
                row = session.query(Game).filter(Game.espn_id == game_id, Game.sport == sport).first()
                if row is None:
                    return None
                h_info = NBA_TEAM_INFO.get(str(row.home_team_id)) if sport == "nba" and row.home_team_id else None
                a_info = NBA_TEAM_INFO.get(str(row.away_team_id)) if sport == "nba" and row.away_team_id else None
                return {
                    "id": game_id,
                    "startTime": row.game_date.isoformat() if row.game_date else None,
                    "status": {"state": row.state or ("post" if row.completed else "pre")},
                    "homeTeam": {
                        "id": row.home_team_id,
                        "abbreviation": h_info.abbr if h_info else row.home_team_abbr,
                        "name": h_info.name if h_info else row.home_team_abbr,
                    },
                    "awayTeam": {
                        "id": row.away_team_id,
                        "abbreviation": a_info.abbr if a_info else row.away_team_abbr,
                        "name": a_info.name if a_info else row.away_team_abbr,
                    },
                }
            finally:
                session.close()
        try:
            found = await asyncio.to_thread(_read_game_row)
            if found is not None:
                return found
        except Exception as exc:
            logger.warning("DB advice game read failed: %s", type(exc).__name__)

    try:
        return await _source_for(sport).get_game_summary(game_id, stale_only=True)
    except Exception:
        return None


@app.post("/games/{game_id}/advice", response_model=AdviceResponse)
async def get_nfl_advice(
    request: Request,
    game_id: str,
    body: AdviceRequest,
    db: Session = Depends(get_db),
):
    """Get AI betting analysis for an NFL game pick."""
    user = resolve_request_user(db, request)
    game_id = validate_game_id_or_raise(game_id)
    async def _nfl_advice_game(gid):
        return await _db_only_advice_game("nfl", gid)

    return await _get_advice_for_game(game_id, "nfl", body, _nfl_advice_game, db, user_id=user.id)


@app.post("/nba/games/{game_id}/advice", response_model=AdviceResponse)
async def get_nba_advice(
    request: Request,
    game_id: str,
    body: AdviceRequest,
    db: Session = Depends(get_db),
):
    """Get AI betting analysis for an NBA game pick."""
    user = resolve_request_user(db, request)
    game_id = validate_game_id_or_raise(game_id)
    async def _nba_advice_game(gid):
        return await _db_only_advice_game("nba", gid)

    return await _get_advice_for_game(game_id, "nba", body, _nba_advice_game, db, user_id=user.id)


@app.get("/leaderboard", response_model=LeaderboardResponse)
async def get_leaderboard(week: int = 1, season: int = 2025, db: Session = Depends(get_db)):
    """Get weekly leaderboard."""
    from src.models import LeaderboardEntry as DBLeaderboardEntry
    
    entries = db.query(DBLeaderboardEntry).filter(
        DBLeaderboardEntry.week == week,
        DBLeaderboardEntry.season == season,
        DBLeaderboardEntry.sport == "nfl",
    ).order_by(DBLeaderboardEntry.total_points.desc()).all()
    
    leaderboard_entries = [
        LeaderboardEntryResponse(
            user_id=entry.user_id,
            username=public_display_name(entry.user),
            display_name=public_display_name(entry.user),
            total_points=entry.total_points,
            predictions_made=entry.predictions_made,
            predictions_correct=entry.predictions_correct,
            accuracy=entry.accuracy,
            rank=idx + 1,
            points_wagered=entry.points_wagered,
            points_won=entry.points_won,
            net_points=entry.net_points,
            roi=entry.roi,
            current_streak=entry.current_streak,
        )
        for idx, entry in enumerate(entries)
    ]
    
    return LeaderboardResponse(
        week=week,
        season=season,
        entries=leaderboard_entries,
        lastUpdated=datetime.now(timezone.utc).isoformat(),
    )


@app.get("/nba/leaderboard", response_model=LeaderboardResponse)
async def get_nba_leaderboard(week: int = 1, season: int = 2025, db: Session = Depends(get_db)):
    """Get weekly leaderboard for NBA."""
    from src.models import LeaderboardEntry as DBLeaderboardEntry

    entries = db.query(DBLeaderboardEntry).filter(
        DBLeaderboardEntry.week == week,
        DBLeaderboardEntry.season == season,
        DBLeaderboardEntry.sport == "nba",
    ).order_by(DBLeaderboardEntry.total_points.desc()).all()

    leaderboard_entries = [
        LeaderboardEntryResponse(
            user_id=entry.user_id,
            username=public_display_name(entry.user),
            display_name=public_display_name(entry.user),
            total_points=entry.total_points,
            predictions_made=entry.predictions_made,
            predictions_correct=entry.predictions_correct,
            accuracy=entry.accuracy,
            rank=idx + 1,
            points_wagered=entry.points_wagered,
            points_won=entry.points_won,
            net_points=entry.net_points,
            roi=entry.roi,
            current_streak=entry.current_streak,
        )
        for idx, entry in enumerate(entries)
    ]

    return LeaderboardResponse(
        week=week,
        season=season,
        entries=leaderboard_entries,
        lastUpdated=datetime.now(timezone.utc).isoformat(),
    )


def _resolve_request_user(request: Request, db: Session):
    return resolve_request_user(db, request)


@app.get("/bankroll", response_model=BankrollResponse)
async def get_bankroll(
    request: Request,
    db: Session = Depends(get_db),
):
    """Get the current user's shared (all-sports) Betting Points bankroll for this week."""
    return _bankroll_response(db, _resolve_request_user(request, db))


def _build_my_stats(db: Session, user) -> "MyStatsResponse":
    from src.models import BettingBankroll, Prediction, user_predictions

    current = get_or_create_bankroll(db, user)
    rows = db.query(BettingBankroll).filter(
        BettingBankroll.user_id == user.id,
        BettingBankroll.sport == SHARED_BANKROLL,
    ).order_by(BettingBankroll.season.asc(), BettingBankroll.week.asc()).all()
    weekly = [
        WeeklyBalancePoint(
            season=r.season,
            week=r.week,
            week_start=date.fromisocalendar(r.season, r.week, 1).isoformat(),
            balance=r.current_balance,
        )
        for r in rows
    ]

    resolved = (
        db.query(Prediction)
        .join(user_predictions, Prediction.id == user_predictions.c.prediction_id)
        .filter(user_predictions.c.user_id == user.id, Prediction.is_correct.isnot(None))
        .order_by(Prediction.resolved_at.desc().nullslast(), Prediction.id.desc())
        .all()
    )
    agg: dict[str, dict] = {
        t: {"wins": 0, "losses": 0, "net": 0}
        for t in ("moneyline", "spread", "over_under", "sgp_power", "sgp_flex", "parlay")
    }
    total_wins = 0
    total_losses = 0
    total_staked = 0
    total_net = 0
    recent_picks: list[RecentPickStat] = []
    for p in resolved:
        ptype = p.prediction_type
        if ptype == "sgp":
            ptype = "sgp_flex" if p.play_type == "flex" else "sgp_power"
        bucket = agg.setdefault(ptype, {"wins": 0, "losses": 0, "net": 0})
        won = bool(p.is_correct)
        stake = int(round(p.wager_amount or 0))
        net = int(round(p.points_awarded or 0))
        bucket["wins" if won else "losses"] += 1
        bucket["net"] += net
        total_wins += 1 if won else 0
        total_losses += 0 if won else 1
        total_staked += stake
        total_net += net
        if len(recent_picks) < 12:
            recent_picks.append(
                RecentPickStat(
                    id=int(p.id),
                    sport=str(p.sport or "nfl"),
                    type=ptype,
                    game_name=str(p.game_name or ""),
                    pick=str(p.pick or ""),
                    won=won,
                    stake=stake,
                    net_points=net,
                    settled_at=p.resolved_at.isoformat() if p.resolved_at else None,
                )
            )
    by_type = [
        BetTypeStats(type=t, wins=v["wins"], losses=v["losses"], net_points=v["net"])
        for t, v in agg.items()
    ]
    n_tot = total_wins + total_losses
    win_rate = round(100.0 * total_wins / n_tot, 1) if n_tot > 0 else None
    roi_pct = round(100.0 * total_net / total_staked, 1) if total_staked > 0 else None
    return MyStatsResponse(
        current_balance=current.current_balance,
        weekly_allotment=current.weekly_allotment,
        week=current.week,
        season=current.season,
        weekly=weekly,
        by_type=by_type,
        wins=total_wins,
        losses=total_losses,
        win_rate=win_rate,
        total_staked=total_staked,
        total_net=total_net,
        roi_pct=roi_pct,
        recent_picks=recent_picks,
    )


@app.get("/my-stats", response_model=MyStatsResponse)
async def get_my_stats(
    request: Request,
    db: Session = Depends(get_db),
):
    """Slim personal stats: current balance, weekly balance history, W-L + net points per bet type."""
    return _build_my_stats(db, _resolve_request_user(request, db))


@app.post("/admin/resolve-predictions", dependencies=[Depends(require_role("admin")), Depends(admin_csrf_header)])
async def trigger_resolve_predictions():
    """Manually trigger the prediction-resolution job (for testing/ops use)."""
    from src.core.database import SessionLocal
    from src.models import Prediction

    def _count():
        db = SessionLocal()
        try:
            straight = db.query(Prediction).filter(
                Prediction.is_correct.is_(None),
                Prediction.prediction_type.notin_(["sgp", "parlay"]),
            ).count()
            sgp_open = db.query(Prediction).filter(
                Prediction.prediction_type == "sgp", Prediction.resolved_at.is_(None)
            ).count()
            parlay_open = db.query(Prediction).filter(
                Prediction.prediction_type == "parlay", Prediction.resolved_at.is_(None)
            ).count()
            return straight, sgp_open, parlay_open
        finally:
            db.close()

    before_straight, before_sgp, before_parlay = _count()
    await _resolve_predictions()
    sgp_resolved = await _ungated(_run_sgp_resolution)()
    parlay_resolved = await _ungated(_run_parlay_resolution)()
    after_straight, after_sgp, after_parlay = _count()
    before = before_straight + before_sgp + before_parlay
    after = after_straight + after_sgp + after_parlay
    return {
        "unresolved_before": before,
        "unresolved_after": after,
        "resolved_this_run": before - after,
        "sgp_resolved_this_run": sgp_resolved,
        "parlay_resolved": parlay_resolved,
    }


# --- Game parlays (Phase 07.2) ---

class ParlayLegIn(BaseModel):
    sport: str
    game_id: str
    market: str
    pick: str
    line: Optional[float] = None  # line AS SHOWN for the picked side
    odds: int  # American price shown
    placement: Optional[str] = None  # "live" marks a live leg; absent keeps the pregame path


class ParlayCreate(BaseModel):
    wager_amount: float
    legs: list[ParlayLegIn]


def _assert_leg_pregame(game: dict, sport: str) -> None:
    """The ONLY lock check for parlay legs (Phase 10 swaps this for live legs)."""
    _assert_game_not_started(game)
    if sport == "mlb":
        _assert_pickable(game, sport)


def _leg_phase(game: dict, sport: str, explicit: bool) -> str:
    """Phase check for a game with NO live-marked leg. `explicit` = some leg on this game sent a
    placement. Pure on the phase (no kickoff check here, that is live-branch only); returns 'pregame'."""
    phase = _game_phase(game)
    if explicit:
        if phase == "live":
            raise _live_refusal(400, "pregame_closed")
        if phase == "final":
            raise _live_refusal(400, "game_final")
    if phase == "live":
        # _assert_game_not_started returns when startTime is missing/unparseable, so refuse here.
        raise HTTPException(status_code=400, detail="Game has already started; picks cannot be made")
    _assert_leg_pregame(game, sport)
    return "pregame"


@app.post("/parlays", response_model=PredictionResponse)
async def create_parlay(
    payload: ParlayCreate,
    request: Request,
    db: Session = Depends(get_db),
):
    from src.core import parlay
    from src.models import Prediction, ParlayLeg

    user = resolve_request_user(db, request)

    legs_in = [leg.model_dump() for leg in payload.legs]
    try:
        parlay.validate_legs(legs_in)
    except parlay.ParlayError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if payload.wager_amount is None or payload.wager_amount <= 0:
        raise HTTPException(status_code=400, detail="Stake must be greater than zero")

    # Unique games: fetch each summary and its ESPN odds once.
    games: dict[tuple[str, str], dict] = {}
    phase_by_game: dict[tuple[str, str], str] = {}
    odds_by_game: dict[tuple[str, str], dict] = {}
    for leg in payload.legs:
        key = (leg.sport, leg.game_id)
        if key in games:
            continue
        source = _source_for(leg.sport)  # 400 on unknown sport
        game_legs = [l for l in payload.legs if (l.sport, l.game_id) == key]
        live_legs = [l for l in game_legs if l.placement == "live"]
        if live_legs:
            # Live game state is always a fresh read (D-02/D-03); the cached state never decides.
            try:
                fresh = await source.get_game_summary(leg.game_id, require_fresh=True)
            except Exception:
                fresh = None
            if not fresh:
                raise _live_refusal(400, "live_unavailable")
            if leg.sport == "mlb":
                _assert_pickable(fresh, "mlb")
            phase = _game_phase(fresh)
            if phase == "final":
                raise _live_refusal(400, "game_final")
            if phase != "live":
                raise _live_refusal(400, "live_unavailable")  # no live line yet
            _live_kickoff_or_raise(fresh)
            for other in game_legs:
                if other.placement == "live":
                    continue
                if other.placement is not None:
                    raise _live_refusal(400, "pregame_closed")
                raise HTTPException(status_code=400, detail="Game has already started; picks cannot be made")
            games[key] = fresh
            phase_by_game[key] = "live"
        else:
            game = await _placement_game(leg.sport, leg.game_id)
            if not game:
                raise HTTPException(status_code=404, detail="Game not found")
            explicit = any(l.placement is not None for l in game_legs)
            phase_by_game[key] = _leg_phase(game, leg.sport, explicit)
            games[key] = game

    _abbrs = _team_abbrs
    has_live = any(p == "live" for p in phase_by_game.values())

    # Cost ordering: with a live leg, everything that needs no live odds runs before the paid fetch.
    if has_live:
        bankroll = _enforce_bankroll_or_raise(db, user)
        if payload.wager_amount > bankroll.current_balance:
            raise HTTPException(status_code=400, detail="Stake is more than your balance")
        try:
            for leg in payload.legs:
                home, away = _abbrs(games[(leg.sport, leg.game_id)])
                parlay.leg_home_line(leg.market, leg.pick, home, away, leg.line)  # validates pick
        except parlay.ParlayError as e:
            raise HTTPException(status_code=400, detail=str(e))

    # Pregame games: stored Odds API row first for NFL/MLB (refused when older than ODDS_MAX_AGE),
    # ESPN for NBA; then price every pregame leg and refuse null prices now.
    for key, game in games.items():
        if phase_by_game[key] != "pregame":
            continue
        sport, game_id = key
        label = game.get("name") or game_id
        try:
            odds_resp, _ = await _get_game_odds_response(game_id, sport)
        except HTTPException as e:
            if e.status_code == 404:
                raise HTTPException(status_code=400, detail=f"Odds not available for {label}")
            raise
        _assert_odds_fresh(odds_resp, sport)
        odds_by_game[key] = odds_resp.model_dump()
    pregame_prices: dict[int, tuple] = {}
    try:
        for idx, leg in enumerate(payload.legs):
            key = (leg.sport, leg.game_id)
            if phase_by_game[key] != "pregame":
                continue
            game = games[key]
            home, away = _abbrs(game)
            label = game.get("name") or leg.game_id
            parlay.leg_home_line(leg.market, leg.pick, home, away, leg.line)  # validates pick
            p_line, p_odds = parlay.current_leg_price(
                odds_by_game[key], home, away, leg.market, leg.pick
            )
            if p_odds is None or (leg.market != "moneyline" and p_line is None):
                raise HTTPException(status_code=400, detail=f"Odds not available for {label}")
            pregame_prices[idx] = (p_line, p_odds)
    except parlay.ParlayError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Live games: ONE sport-level fresh fetch per sport for this request.
    live_quotes_by_game: dict[tuple[str, str], dict] = {}
    live_now = None
    if has_live:
        by_sport: dict[str, dict] = {}
        for (sport, game_id), phase in phase_by_game.items():
            if phase == "live":
                by_sport.setdefault(sport, {})[game_id] = games[(sport, game_id)]
        for sport, sport_games in by_sport.items():
            results = await live_quotes.get_live_quotes(sport, sport_games, require_fresh=True)
            for game_id, game in sport_games.items():
                res = results.get(game_id)
                if res is None or res.status != "ok" or not res.quote:
                    raise _live_refusal(400, "live_unavailable")
                live_quotes_by_game[(sport, game_id)] = res.quote
        live_now = _live_now()  # captured after the last fetch returns

    checks = []
    prepared = []
    try:
        for idx, leg in enumerate(payload.legs):
            key = (leg.sport, leg.game_id)
            game = games[key]
            home, away = _abbrs(game)
            label = game.get("name") or leg.game_id
            parlay.leg_home_line(leg.market, leg.pick, home, away, leg.line)  # validates pick
            if phase_by_game[key] == "live":
                quote = live_quotes_by_game[key]
                try:
                    live_quotes.assert_market_live(quote, leg.market, live_now)
                except live_quotes.LiveQuoteError as e:
                    code = e.code if e.code in ("live_off", "live_stale") else "live_unavailable"
                    raise _live_refusal(400, code)
                cur_line, cur_odds = live_odds.live_price(quote, leg.market, leg.pick, home, away)
                if cur_odds is None or (leg.market != "moneyline" and cur_line is None):
                    raise _live_refusal(400, "live_unavailable")
            else:
                cur_line, cur_odds = pregame_prices[idx]
            checks.append({
                "sport": leg.sport, "game_id": leg.game_id, "market": leg.market,
                "pick": leg.pick, "home_abbr": home, "away_abbr": away,
                "shown_line": leg.line, "shown_odds": leg.odds,
                "cur_home_line": cur_line, "cur_odds": cur_odds,
            })
            prepared.append((leg, game, cur_line, cur_odds, home, away))
        moved = parlay.find_moved_legs(checks)
    except parlay.ParlayError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if moved:
        for m in moved:
            q = live_quotes_by_game.get((m["sport"], m["game_id"]))
            if q is not None:
                m["new_provider"] = q.get("provider")
                m["new_fetched_at"] = _iso_z(q.get("fetched_at"))
        raise _odds_moved_error(moved)

    bankroll = _enforce_bankroll_or_raise(db, user)
    if payload.wager_amount > bankroll.current_balance:
        raise HTTPException(status_code=400, detail="Stake is more than your balance")

    try:
        decs = []
        for leg, _g, _l, cur_odds, _h, _a in prepared:
            decs.append((f"{leg.sport}:{leg.game_id}", round(parlay.american_to_decimal(cur_odds), 6)))
        total_dec = parlay.combined_decimal(decs)
    except parlay.ParlayError as e:
        raise HTTPException(status_code=400, detail=str(e))

    game_labels = []
    for game in games.values():
        home, away = _abbrs(game)
        game_labels.append(f"{away} @ {home}")
    starts = [s for s in (_as_naive_utc(g.get("startTime")) for g in games.values()) if s]

    try:
        pred = Prediction(
            prediction_type="parlay",
            sport="mixed",
            game_id="parlay",
            game_name=("Parlay: " + " / ".join(game_labels))[:200],
            pick=f"{len(prepared)} legs",
            confidence=0.5,
            wager_amount=payload.wager_amount,
            payout_multiplier=round(total_dec - 1, 6),
            parlay_decimal_placed=total_dec,
            game_start_time=min(starts) if starts else None,
            scoring_version=3,
            is_locked=False,
            placed_live=has_live,
        )
        pred.users.append(user)
        db.add(pred)
        db.flush()
        for (leg, game, cur_line, cur_odds, home, away), (_k, dec) in zip(prepared, decs):
            leg_key = (leg.sport, leg.game_id)
            leg_quote = live_quotes_by_game.get(leg_key) if phase_by_game[leg_key] == "live" else None
            db.add(ParlayLeg(
                placed_live=leg_quote is not None,
                odds_source=leg_quote.get("source") if leg_quote else None,
                odds_provider=leg_quote.get("provider") if leg_quote else None,
                odds_as_of=(leg_quote.get("as_of") or {}).get(leg.market) if leg_quote else None,
                prediction_id=pred.id,
                sport=leg.sport,
                game_id=leg.game_id,
                game_name=clip(f"{away} @ {home}", COLUMN_LIMITS["predictions.game_name"]),
                game_start_time=_as_naive_utc(game.get("startTime")),
                market=leg.market,
                pick=leg.pick,
                line=cur_line,
                odds_at_pick=cur_odds,
                decimal_at_pick=dec,
                leg_status="pending",
            ))
        db.flush()
        _record_pick(db, bankroll)  # commits; a parlay counts as one pick
    except Exception:
        db.rollback()
        raise
    db.refresh(pred)

    return PredictionResponse(
        id=pred.id,
        game_id=pred.game_id,
        game_name=pred.game_name,
        sport=pred.sport,
        prediction_type=pred.prediction_type,
        pick=pred.pick,
        confidence=pred.confidence,
        wager_amount=pred.wager_amount,
        payout_multiplier=pred.payout_multiplier,
        game_start_time=str(pred.game_start_time) if pred.game_start_time else None,
        is_locked=pred.is_locked,
        is_correct=pred.is_correct,
        points_awarded=pred.points_awarded,
        created_at=pred.created_at.isoformat() if pred.created_at else "",
        placed_live=has_live,
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
