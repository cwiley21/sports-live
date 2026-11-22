"""Live player-data ingestion: game discovery + automatic box-score ingest of final games.

This is a SIBLING 15-minute APScheduler job that reuses ``is_ready_to_resolve`` (final + 4h
buffer); it does NOT change ``_resolve_predictions``.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import update

from src.core.resolution import is_ready_to_resolve
from src.ingest.ingest import (
    TERMINAL_STATES, ingest_game, is_ingest_final, mlb_suspension_observed, upsert_game_stub,
)
from src.ingest.sports import get_parser
from src.models import Game

logger = logging.getLogger(__name__)

# Authoring-time probe (2026-10-20): per-day scoreboard (?dates=YYYYMMDD) returned 200 for NBA and NFL.
SCOREBOARD_DAY_SUPPORTED = True
CANDIDATE_LIMIT = 25
LIVE_SPORTS = ("nfl", "nba", "mlb")
_MLB_OFFSEASON_MONTHS = (12, 1, 2)
_TERMINAL = tuple(sorted(TERMINAL_STATES))
_POSTPONED = {"STATUS_POSTPONED"}
_CANCELED = {"STATUS_CANCELED", "STATUS_CANCELLED"}


def parse_espn_date(s) -> Optional[datetime]:
    """ESPN '2026-01-03T00:00Z' -> naive UTC datetime (None when missing/bad)."""
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _stub(db_factory, sport: str, item: dict) -> int:
    gd = parse_espn_date(item.get("date"))
    if gd is None:
        logger.warning("skipping %s event %s without a date", sport, item.get("id"))
        return 0
    db = db_factory()
    try:
        upsert_game_stub(db, sport, str(item["id"]), state=item.get("state"), game_date=gd,
                         season_type=item.get("season_type"), week=item.get("week"))
        return 1
    finally:
        db.close()


async def _discover_by_day(db_factory, client, sport: str, now: datetime) -> int:
    n = 0
    if sport == "mlb" and now.month in _MLB_OFFSEASON_MONTHS:
        return 0
    for off in range(-1, 8):
        day = (now + timedelta(days=off)).strftime("%Y%m%d")
        try:
            for item in await client.list_scoreboard_event_ids(sport, day):
                n += _stub(db_factory, sport, item)
        except Exception:
            logger.warning("scoreboard discovery failed for %s %s", sport, day, exc_info=True)
    return n


async def _discover_fallback(db_factory, client, sport: str, now: datetime) -> int:
    n = 0
    if sport == "mlb" and now.month in _MLB_OFFSEASON_MONTHS:
        return 0
    season = get_parser(sport).current_espn_year(now.date())
    if sport == "nfl":
        db = db_factory()
        try:
            last = (db.query(Game).filter(Game.sport == "nfl", Game.week.isnot(None))
                    .order_by(Game.game_date.desc()).first())
            stype, week = (last.season_type, last.week) if last else (2, 1)
        finally:
            db.close()
        for w in (week - 1, week, week + 1):
            if w < 1:
                continue
            try:
                for item in await client.list_nfl_week_scoreboard(season, stype, w):
                    n += _stub(db_factory, sport, item)
            except Exception:
                logger.warning("nfl week discovery failed (week %s)", w, exc_info=True)
    else:
        for t in (1, 2, 3):
            try:
                ids = await client.list_season_event_ids(sport, season, t)
            except Exception:
                logger.warning("%s event list failed (type %s)", sport, t, exc_info=True)
                continue
            db = db_factory()
            try:
                known = {r[0] for r in db.query(Game.espn_id).filter(Game.sport == sport).all()}
            finally:
                db.close()
            for eid in ids:
                if eid in known:
                    continue
                try:
                    ev = await client.get_core_event(sport, eid)
                    n += _stub(db_factory, sport, {"id": eid, "date": ev.get("date"), "season_type": t})
                except Exception:
                    logger.warning("core event fetch failed for %s", eid, exc_info=True)
    return n


async def discover_games(db_factory: Callable, client, sports=LIVE_SPORTS, now: Optional[datetime] = None) -> int:
    """Upsert stub games rows (today-1..today+7). Returns number of stubs written."""
    now = now or datetime.utcnow()
    total = 0
    for sport in sports:
        if SCOREBOARD_DAY_SUPPORTED:
            total += await _discover_by_day(db_factory, client, sport, now)
        else:
            total += await _discover_fallback(db_factory, client, sport, now)
    return total


async def ingest_final_games(db_factory: Callable, client=None, now: Optional[datetime] = None) -> dict:
    """Ingest box scores of final games past the settle buffer, once each (box_ingested_at)."""
    if client is None:
        from src.ingest.espn_client import EspnIngestClient
        async with EspnIngestClient() as c:
            return await ingest_final_games(db_factory, c, now)
    now = now or datetime.utcnow()
    out = {"ingested": 0, "terminal": 0, "excluded": 0, "failed": 0, "stale": 0}

    db = db_factory()
    try:
        res = db.execute(update(Game).where(
            Game.state != "post", Game.state.notin_(_TERMINAL),
            Game.game_date < now - timedelta(days=7), Game.box_ingested_at.is_(None),
        ).values(state="stale"))
        db.commit()
        out["stale"] = res.rowcount or 0
        if out["stale"]:
            logger.warning("marked %d stale games", out["stale"])
        cands = [(g.sport, g.espn_id) for g in db.query(Game).filter(
            Game.box_ingested_at.is_(None), Game.game_date < now - timedelta(hours=4),
            Game.state.notin_(_TERMINAL),
        ).order_by(Game.game_date.desc()).limit(CANDIDATE_LIMIT).all()]
    finally:
        db.close()

    for sport, eid in cands:
        db = db_factory()
        try:
            summary = await client.get_summary(sport, eid)
            pg = get_parser(sport).parse_game(summary)
            if pg.status_name in _POSTPONED or pg.status_name in _CANCELED:
                upsert_game_stub(db, sport, eid, state="postponed" if pg.status_name in _POSTPONED else "canceled",
                                 game_date=pg.game_date)
                out["terminal"] += 1
                continue
            game = db.query(Game).filter(Game.espn_id == eid).one()
            start = game.game_date or pg.game_date
            if sport == "mlb" and mlb_suspension_observed(pg, summary):
                # Sticky flag only; NOT terminal: a game resumed within 7 days must still ingest.
                game.was_suspended = 1
                db.commit()
            if start is not None and is_ingest_final(sport, pg) and is_ready_to_resolve(pg.state, start, now):
                r = await ingest_game(db, client, sport, eid, summary=summary)
                if r.status == "ingested":
                    out["ingested"] += 1
                elif r.status == "excluded":
                    out["excluded"] += 1
            else:
                upsert_game_stub(db, sport, eid, state=pg.state, game_date=pg.game_date, season=pg.season,
                                 season_type=pg.season_type, week=pg.week, home_score=pg.home_score,
                                 away_score=pg.away_score)
        except Exception:
            db.rollback()
            out["failed"] += 1
            logger.warning("ingest of %s %s failed", sport, eid, exc_info=True)
        finally:
            db.close()
    return out


def _record_health(name: str, error=None) -> None:
    """Short, isolated health write for provider 'espn'. Never raises."""
    try:
        from src.core.database import SessionLocal
        from src.jobs import health
        with SessionLocal() as db:
            if error is None:
                health.record_success(db, "espn", name)
            else:
                health.record_failure(db, "espn", name, error)
            db.commit()
    except Exception:
        logger.warning("ingest health write failed for %s", name, exc_info=True)


def _safe(name: str, fn):
    from src.jobs.leader import leader_gated

    async def work():
        try:
            await fn()
        except Exception as exc:
            logger.exception("ingest job %s failed", name)
            _record_health(name, exc)
        else:
            _record_health(name)

    work.__name__ = name
    return leader_gated(work, job_id=name)


STARTUP_DELAY = timedelta(minutes=2)


def _last_success(job_id: str) -> Optional[datetime]:
    from src.core.database import SessionLocal
    from src.jobs import health
    with SessionLocal() as db:
        return health.last_success(db, "espn", job_id)


def first_run_at(job_id: str, interval: timedelta, now: datetime,
                 last_success_fn: Callable[[str], Optional[datetime]] = _last_success) -> datetime:
    """When a job should first fire after startup.

    APScheduler interval jobs otherwise first fire one full interval after start, so a server
    restarted more often than the interval (``--reload`` during development) never runs them.
    Catch up 2 min after startup when overdue; otherwise keep the cadence from the last success
    so frequent restarts do not re-run a sweep that just finished. Times are naive UTC.
    """
    try:
        last = last_success_fn(job_id)
    except Exception:
        logger.warning("could not read last success for %s; running soon", job_id, exc_info=True)
        last = None
    soon = now + STARTUP_DELAY
    return soon if last is None else max(soon, last + interval)


def register_ingest_jobs(scheduler, now: Optional[datetime] = None,
                         last_success_fn: Callable[[str], Optional[datetime]] = _last_success) -> None:
    """Register the ingest interval jobs. Each job opens its own client + short sessions."""
    from src.core.database import SessionLocal
    from src.ingest.espn_client import EspnIngestClient
    from src.ingest.rosters import refresh_all_rosters, refresh_rosters_for_upcoming_games

    async def _final():
        async with EspnIngestClient() as c:
            await ingest_final_games(SessionLocal, c)

    async def _discover():
        async with EspnIngestClient() as c:
            await discover_games(SessionLocal, c)

    async def _rosters_all():
        # Roster/status only (~1 request per team): trades and releases land within hours.
        async with EspnIngestClient() as c:
            for sport in LIVE_SPORTS:
                await refresh_all_rosters(SessionLocal, c, sport, bios=False)

    async def _player_bios():
        # The slow part (~1 request per stale player); bios change rarely, so once a day.
        async with EspnIngestClient() as c:
            for sport in LIVE_SPORTS:
                await refresh_all_rosters(SessionLocal, c, sport, bios=True)

    async def _rosters_upcoming():
        async with EspnIngestClient() as c:
            await refresh_rosters_for_upcoming_games(SessionLocal, c)

    now = now or datetime.utcnow()
    for job_id, fn, kw, catch_up in (
        ("ingest_final_games", _final, {"minutes": 15}, False),
        ("discover_games", _discover, {"hours": 6}, True),
        ("refresh_rosters_all", _rosters_all, {"hours": 3}, True),
        ("refresh_player_bios", _player_bios, {"hours": 24}, True),
        ("refresh_rosters_upcoming", _rosters_upcoming, {"minutes": 15}, False),
    ):
        extra = {}
        if catch_up:
            # Aware UTC: APScheduler reads a naive datetime as scheduler-local time.
            extra["next_run_time"] = first_run_at(
                job_id, timedelta(**kw), now, last_success_fn).replace(tzinfo=timezone.utc)
        scheduler.add_job(_safe(job_id, fn), "interval", id=job_id, max_instances=1, coalesce=True,
                          replace_existing=True, **kw, **extra)
