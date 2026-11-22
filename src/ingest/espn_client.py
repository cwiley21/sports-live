"""Rate-limited, uncached ESPN client for player-data ingestion (Phase 05.1).

All ingest HTTP goes through EspnIngestClient. It never uses FreshOrStaleCache and has its own
circuit breaker ("espn_ingest") so ingest/backfill failures cannot open the live app's
`espn_circuit_breaker`.

Rate limiting: a single module-level limiter (~1 request/second by default) is shared by every
EspnIngestClient instance and scheduled job in the process, so concurrent jobs inside the server
never exceed the limit combined. The backfill process and the server are separate processes and
are NOT rate-coordinated (worst case ~2 req/s combined).
"""

import asyncio
import logging
import re
import time
from typing import Any, Optional

import httpx

from src.config import settings
from src.core.resilience import (
    CircuitBreaker,
    CircuitBreakerOpenError,
    RetryPolicy,
    espn_background_policy,
    redact_url,
    retry_with_backoff,
)

logger = logging.getLogger("nfl_live.ingest.espn")

SITE_BASE = "https://site.api.espn.com/apis/site/v2/sports"
CORE_BASE = "https://sports.core.api.espn.com/v2/sports"
ATHLETE_BASE = "https://site.web.api.espn.com/apis/common/v3/sports"

_SPORT_PATH = {"nfl": "football/nfl", "nba": "basketball/nba", "mlb": "baseball/mlb"}
_SPORT_CORE = {
    "nfl": "football/leagues/nfl",
    "nba": "basketball/leagues/nba",
    "mlb": "baseball/leagues/mlb",
}

_EVENT_ID_RE = re.compile(r"/events/(\d+)")


class IngestFetchError(Exception):
    """Raised when an ingest fetch fails permanently (4xx, exhausted retries, open breaker)."""

    def __init__(self, url: str, status: Optional[int] = None, reason: str = ""):
        self.url = redact_url(url)
        self.status = status
        self.reason = reason
        super().__init__(f"Ingest fetch failed for {self.url} (status={status}) {reason}".strip())


# Dedicated breaker: never shared with the live app's espn_circuit_breaker.
ingest_circuit_breaker = CircuitBreaker(
    "espn_ingest",
    settings.espn_circuit_breaker_threshold,
    settings.espn_circuit_breaker_cooldown_seconds,
)


def _clock() -> float:
    return time.monotonic()


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


class _RateLimiter:
    """Enforces a minimum interval between acquisitions (monotonic clock + lock + sleep)."""

    def __init__(self, rps: float):
        self.interval = 1.0 / rps if rps and rps > 0 else 0.0
        self._next_at = 0.0
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Optional[asyncio.AbstractEventLoop] = None

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    async def acquire(self) -> None:
        if self.interval <= 0:
            return
        async with self._get_lock():
            now = _clock()
            wait = self._next_at - now
            if wait > 0:
                await _sleep(wait)
                now = now + wait
            self._next_at = max(now, self._next_at) + self.interval


_limiter = _RateLimiter(settings.ingest_requests_per_second)

_league_team_ids_cache: dict[str, set[str]] = {}


def _policy() -> RetryPolicy:
    policy = espn_background_policy()
    policy.timeout = settings.ingest_http_timeout_seconds
    return policy


def _sport_path(sport: str) -> str:
    try:
        return _SPORT_PATH[sport]
    except KeyError:
        raise ValueError(f"Unsupported sport: {sport!r}")


def _core_path(sport: str) -> str:
    _sport_path(sport)
    return _SPORT_CORE[sport]


def _event_id_from_ref(item: Any) -> Optional[str]:
    ref = item.get("$ref") if isinstance(item, dict) else None
    if not ref:
        return None
    m = _EVENT_ID_RE.search(ref)
    return m.group(1) if m else None


class EspnIngestClient:
    """Async context manager owning one httpx.AsyncClient; all calls rate-limited and uncached."""

    def __init__(self, rps: Optional[float] = None, transport: Optional[httpx.AsyncBaseTransport] = None):
        self._own_limiter = _RateLimiter(rps) if rps is not None else None
        self._transport = transport
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self) -> "EspnIngestClient":
        self._client = httpx.AsyncClient(
            timeout=settings.ingest_http_timeout_seconds,
            transport=self._transport,
            follow_redirects=True,
        )
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _get_json(self, url: str, params: Optional[dict] = None, allow_404: bool = False) -> Any:
        if self._client is None:
            raise RuntimeError("EspnIngestClient must be used as an async context manager")
        limiter = self._own_limiter or _limiter

        async def _call() -> httpx.Response:
            await limiter.acquire()
            resp = await self._client.get(url, params=params)
            if resp.status_code >= 500:
                resp.raise_for_status()
            # 4xx: the upstream answered; do not retry and do not count against the breaker.
            return resp

        try:
            resp = await retry_with_backoff(
                _call, _policy(), breaker=ingest_circuit_breaker, source="espn_ingest"
            )
        except CircuitBreakerOpenError as e:
            raise IngestFetchError(url, None, "circuit breaker open") from e
        except httpx.HTTPStatusError as e:
            raise IngestFetchError(url, e.response.status_code, "retries exhausted") from e
        except httpx.HTTPError as e:
            raise IngestFetchError(url, None, f"{type(e).__name__}: retries exhausted") from e

        if resp.status_code >= 400:
            if resp.status_code == 404 and allow_404:
                return None
            logger.warning("Ingest GET %s -> %d", redact_url(str(resp.url)), resp.status_code)
            raise IngestFetchError(url, resp.status_code)
        try:
            return resp.json()
        except ValueError as e:
            raise IngestFetchError(url, resp.status_code, "invalid JSON") from e

    # ---- site API ----

    async def get_summary(self, sport: str, event_id: str) -> dict:
        return await self._get_json(f"{SITE_BASE}/{_sport_path(sport)}/summary", {"event": event_id})

    async def list_teams(self, sport: str) -> list[dict]:
        data = await self._get_json(f"{SITE_BASE}/{_sport_path(sport)}/teams")
        teams = []
        for sp in data.get("sports", []):
            for lg in sp.get("leagues", []):
                for t in lg.get("teams", []):
                    team = t.get("team", t)
                    teams.append({
                        "id": str(team.get("id")),
                        "abbreviation": team.get("abbreviation"),
                        "displayName": team.get("displayName"),
                    })
        return teams

    async def get_roster(self, sport: str, team_id: str) -> dict:
        return await self._get_json(f"{SITE_BASE}/{_sport_path(sport)}/teams/{team_id}/roster")

    async def get_athlete(self, sport: str, espn_id: str) -> Optional[dict]:
        return await self._get_json(
            f"{ATHLETE_BASE}/{_sport_path(sport)}/athletes/{espn_id}", allow_404=True
        )

    async def league_team_ids(self, sport: str) -> set[str]:
        cached = _league_team_ids_cache.get(sport)
        if cached is not None:
            return cached
        ids = {t["id"] for t in await self.list_teams(sport)}
        _league_team_ids_cache[sport] = ids
        return ids

    @staticmethod
    def _scoreboard_items(data: dict, season_type: Optional[int], week: Optional[int]) -> list[dict]:
        items = []
        for ev in (data or {}).get("events", []):
            date = ev.get("date")
            if not date or not ev.get("id"):
                continue
            state = ((ev.get("status") or {}).get("type") or {}).get("state")
            items.append({
                "id": str(ev["id"]),
                "state": state,
                "date": date,
                "season_type": (ev.get("season") or {}).get("type", season_type),
                "week": (ev.get("week") or {}).get("number", week),
            })
        return items

    async def list_nfl_week_scoreboard(self, season: int, season_type: int, week: int) -> list[dict]:
        data = await self._get_json(
            f"{SITE_BASE}/{_sport_path('nfl')}/scoreboard",
            {"seasontype": season_type, "week": week, "dates": season},
        )
        return self._scoreboard_items(data, season_type, week)

    async def list_scoreboard_event_ids(self, sport: str, yyyymmdd: str) -> list[dict]:
        data = await self._get_json(
            f"{SITE_BASE}/{_sport_path(sport)}/scoreboard", {"dates": yyyymmdd}
        )
        return [
            {"id": i["id"], "state": i["state"], "date": i["date"]}
            for i in self._scoreboard_items(data, None, None)
        ]

    # ---- core API ----

    async def get_core_event(self, sport: str, event_id: str) -> dict:
        return await self._get_json(f"{CORE_BASE}/{_core_path(sport)}/events/{event_id}")

    async def list_nfl_week_event_ids(self, season: int, season_type: int, week: int) -> list[str]:
        url = f"{CORE_BASE}/{_core_path('nfl')}/seasons/{season}/types/{season_type}/weeks/{week}/events"
        data = await self._get_json(url, {"limit": 50}, allow_404=True)
        if not data:
            return []
        return self._dedupe(_event_id_from_ref(i) for i in data.get("items", []))

    async def list_nba_event_ids(self, season: int, season_type: int) -> list[str]:
        return await self.list_season_event_ids("nba", season, season_type)

    async def list_season_event_ids(self, sport: str, season: int, season_type: int) -> list[str]:
        url = f"{CORE_BASE}/{_core_path(sport)}/seasons/{season}/types/{season_type}/events"
        ids: list[Optional[str]] = []
        page = 1
        while True:
            data = await self._get_json(url, {"limit": 1000, "page": page}, allow_404=True)
            if not data:
                break
            ids.extend(_event_id_from_ref(i) for i in data.get("items", []))
            page_count = data.get("pageCount") or 1
            index = data.get("pageIndex") or page
            if index >= page_count:
                break
            page = index + 1
        return self._dedupe(ids)

    @staticmethod
    def _dedupe(ids) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for i in ids:
            if i and i not in seen:
                seen.add(i)
                out.append(i)
        return out
