"""Cached public service layer for the Leagues page (standings, bracket, default sport).

Every ESPN call goes through the shared retry policy and circuit breaker. Results live in
FreshOrStaleCache instances so an upstream failure serves the last good copy with `is_stale`
True; with no copy at all the caller gets StandingsUnavailable (a generic error, no upstream
detail). NFL and NBA standings read the database first (finals we stored), falling through to ESPN
only when the DB has nothing; MLB standings and the bracket stay ESPN-only. Cache keys are only (sport, season) with the sport validated, so the
keyspace is bounded. Logs carry the sport and the error class only, never a URL.
"""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Optional

from src.config.settings import settings
from src.core.resilience import (
    FreshOrStaleCache,
    espn_circuit_breaker,
    espn_live_policy,
    retry_with_backoff,
)
from src.core.upstream import coalesce
from src.data.standings import (
    SPORTS,
    _phase_for_year,
    _url_for,
    detect_phase,
    parse_standings,
)
from src.data.standings_bracket import (
    _scoreboard_url,
    build_bracket,
    collect_postseason_events,
    postseason_windows,
)
from src.data.standings_models import BracketResponse, StandingsResponse
from src.providers.espn import transport as espn_transport

logger = logging.getLogger(__name__)

SPORT_ORDER = ("nfl", "nba", "mlb")
DEFAULT_SPORT_TTL = 300

_standings_cache: FreshOrStaleCache = FreshOrStaleCache(ttl_seconds=settings.cache_ttl_standings, maxsize=64)
_season_cache: FreshOrStaleCache = FreshOrStaleCache(ttl_seconds=settings.cache_ttl_standings, maxsize=16)
_bracket_live_cache: FreshOrStaleCache = FreshOrStaleCache(ttl_seconds=settings.cache_ttl_bracket_live, maxsize=64)
_bracket_final_cache: FreshOrStaleCache = FreshOrStaleCache(ttl_seconds=settings.cache_ttl_bracket_final, maxsize=64)
_default_sport_cache: FreshOrStaleCache = FreshOrStaleCache(ttl_seconds=DEFAULT_SPORT_TTL, maxsize=4)


class StandingsUnavailable(Exception):
    """No fresh data and no last good copy. Carries no upstream detail."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _check_sport(sport: str) -> str:
    if sport not in SPORTS:
        raise ValueError("unsupported sport")
    return sport


# ---------------------------------------------------------------- resilient upstream client

class _ResilientClient:
    """Wraps one pooled client so each GET gets the shared ESPN retry policy and breaker."""

    def __init__(self, client: Any):
        self._client = client

    async def get(self, url: str, **kwargs: Any) -> Any:
        async def do() -> Any:
            response = await self._client.get(url, **kwargs)
            response.raise_for_status()
            return response

        return await retry_with_backoff(do, espn_live_policy(), breaker=espn_circuit_breaker, source="espn")


@asynccontextmanager
async def _resilient_client(*, timeout: float = 5.0, provider: str = "espn"):
    async with espn_transport.upstream_client(timeout=timeout, provider=provider) as client:
        yield _ResilientClient(client)


async def _get_json(url: str, params: dict) -> Any:
    return await espn_transport.get_json(url, params=params, client_factory=_resilient_client)


# ---------------------------------------------------------------- season resolution

async def _resolve(sport: str) -> dict:
    """One cheap default-feed read: the season windows and the group season (never top-level)."""
    cached = _season_cache.get_fresh(sport)
    if cached is not None:
        return cached
    try:
        raw = await _get_json(_url_for(sport), {"level": 3})
        seasons = raw["seasons"]
        group_season: Optional[int] = None
        for conf in raw.get("children") or []:
            for grp in (conf.get("children") or [conf]):
                value = (grp.get("standings") or {}).get("season")
                if value is not None:
                    group_season = int(value)
                    break
            if group_season is not None:
                break
        info = {"seasons": seasons, "group_season": group_season}
        detect_phase(sport, seasons, _now())  # validates the windows
    except Exception as exc:
        logger.warning("standings season resolution failed sport=%s error=%s", sport, type(exc).__name__)
        stale = _season_cache.get_stale(sport)
        if stale is None:
            raise StandingsUnavailable() from None
        stale.pop("is_stale", None)
        return stale
    _season_cache.store(sport, info)
    return info


def _resolved_year(sport: str, info: dict, now: datetime) -> int:
    try:
        return detect_phase(sport, info["seasons"], now)[1]
    except ValueError:
        if info.get("group_season") is not None:
            return int(info["group_season"])
        raise


# ---------------------------------------------------------------- standings

@coalesce
async def _build_standings(sport: str, season: int) -> StandingsResponse:
    raw = await _get_json(_url_for(sport), {"level": 3, "season": season})
    return parse_standings(sport, raw, season_override=season, now=_now())


def _db_standings_sync(sport: str, season: Optional[int]) -> Optional[StandingsResponse]:
    from src.core.database import SessionLocal
    from src.data.standings_db import build_db_standings

    db = SessionLocal()
    try:
        return build_db_standings(db, sport, season)
    finally:
        db.close()


async def _db_standings(sport: str, season: Optional[int]) -> Optional[StandingsResponse]:
    try:
        return await asyncio.to_thread(_db_standings_sync, sport, season)
    except Exception as exc:
        logger.warning("db standings failed sport=%s error=%s", sport, type(exc).__name__)
        return None


async def get_standings(sport: str, season: Optional[int] = None) -> StandingsResponse:
    return (await get_standings_with_source(sport, season))[0]


async def get_standings_with_source(sport: str, season: Optional[int] = None) -> tuple[StandingsResponse, str]:
    _check_sport(sport)
    if sport in ("nfl", "nba"):
        built = await _db_standings(sport, season)
        if built is not None:
            return built, "db"
    return await _espn_standings(sport, season), "espn"


async def _espn_standings(sport: str, season: Optional[int]) -> StandingsResponse:
    try:
        if season is None:
            season = _resolved_year(sport, await _resolve(sport), _now())
    except StandingsUnavailable:
        raise
    except Exception as exc:
        logger.warning("standings season resolution failed sport=%s error=%s", sport, type(exc).__name__)
        raise StandingsUnavailable() from None
    key = f"{sport}:{season}"
    fresh = _standings_cache.get_fresh(key)
    if fresh is not None:
        return fresh.model_copy(deep=True)
    try:
        result = await _build_standings(sport, season)
    except Exception as exc:
        logger.warning("standings fetch failed sport=%s error=%s", sport, type(exc).__name__)
        stale = _standings_cache.get_stale(key)
        if stale is None:
            raise StandingsUnavailable() from None
        return stale.model_copy(update={"is_stale": True})
    _standings_cache.store(key, result)
    return result.model_copy(deep=True)


# ---------------------------------------------------------------- bracket

@coalesce
async def _build_bracket(sport: str, season: int) -> BracketResponse:
    info = await _resolve(sport)
    now = _now()
    phase, year, chip = _phase_for_year(sport, info["seasons"], season, now)
    if year != season:
        raise ValueError("season not available")
    windows = postseason_windows(info["seasons"], season)
    events = await collect_postseason_events(sport, windows, now, client_factory=_resilient_client)
    return build_bracket(sport, season, events, now, chip, phase)


def _bracket_fresh(key: str) -> Optional[BracketResponse]:
    return _bracket_final_cache.get_fresh(key) or _bracket_live_cache.get_fresh(key)


def _bracket_stale(key: str) -> Optional[BracketResponse]:
    return _bracket_final_cache.get_stale(key) or _bracket_live_cache.get_stale(key)


async def get_bracket(sport: str, season: Optional[int] = None) -> BracketResponse:
    _check_sport(sport)
    try:
        if season is None:
            season = _resolved_year(sport, await _resolve(sport), _now())
    except StandingsUnavailable:
        raise
    except Exception as exc:
        logger.warning("bracket season resolution failed sport=%s error=%s", sport, type(exc).__name__)
        raise StandingsUnavailable() from None
    key = f"{sport}:{season}"
    fresh = _bracket_fresh(key)
    if fresh is not None:
        return fresh.model_copy(deep=True)
    try:
        result = await _build_bracket(sport, season)
    except Exception as exc:
        logger.warning("bracket build failed sport=%s error=%s", sport, type(exc).__name__)
        stale = _bracket_stale(key)
        if stale is None:
            raise StandingsUnavailable() from None
        return stale.model_copy(update={"is_stale": True})
    if result.phase == "offseason":
        _bracket_final_cache.store(key, result)
    else:
        _bracket_live_cache.store(key, result)
    return result.model_copy(deep=True)


def bracket_ttl(phase: str) -> int:
    """Cache lifetime for a bracket phase (completed seasons are long-lived)."""
    return settings.cache_ttl_bracket_final if phase == "offseason" else settings.cache_ttl_bracket_live


# ---------------------------------------------------------------- default sport

def _soonest_pre_event(payload: Any, now: datetime) -> Optional[datetime]:
    best: Optional[datetime] = None
    for ev in (payload or {}).get("events") or []:
        state = (((ev.get("status") or {}).get("type")) or {}).get("state")
        if state != "pre":
            continue
        try:
            when = datetime.fromisoformat(str(ev["date"]).replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if when < now:
            continue
        if best is None or when < best:
            best = when
    return best


async def get_default_sport(now: Optional[datetime] = None) -> str:
    """Sport with the soonest upcoming game; ties NFL, NBA, MLB; any failure gives nfl."""
    cached = _default_sport_cache.get_fresh("default")
    if cached is not None:
        return cached
    now = now or _now()
    try:
        payloads = await asyncio.gather(*(_get_json(_scoreboard_url(s), {}) for s in SPORT_ORDER))
        times = [_soonest_pre_event(p, now) for p in payloads]
        candidates = [(t, i) for i, t in enumerate(times) if t is not None]
        sport = SPORT_ORDER[min(candidates)[1]] if candidates else "nfl"
    except Exception as exc:
        logger.warning("default sport lookup failed error=%s", type(exc).__name__)
        return "nfl"
    _default_sport_cache.store("default", sport)
    return sport
