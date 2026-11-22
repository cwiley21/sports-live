"""stats.nba.com HTTP layer: the ONLY module that calls the host.

Design (Phase 14, D-01, 14-NBA-API-EVAL.md):
- The host is a hard-coded constant. There is no URL setting, redirects are never followed and
  the endpoint name must match a strict regex, so nothing user-controlled can steer a request.
- stats.nba.com answers a block by hanging, not with an error, so a timeout is the block signal.
  The other block signal is HTTP 403. Three timeouts or 403s in a row open a module-level circuit
  breaker that stops all calls for an hour. A 429 is a throttle, not a block: it is never retried
  here but does not count toward the breaker.
- Every attempt also has a wall-clock deadline (REQUEST_DEADLINE_CAP at most), because the httpx
  read timeout is per chunk and a host that trickles bytes would never trip it.
- One request is in flight at a time, spaced by a minimum interval plus random jitter.
- Error messages carry fixed text plus the endpoint name only: never a body, header or query.
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import time
import weakref

import httpx

from src.config.settings import settings
from src.core.resilience import CircuitBreaker
from src.providers.base import ProviderThrottled, ProviderTransientError

BASE = "https://stats.nba.com/stats/"
MAX_BODY_BYTES = 10 * 1024 * 1024
# Seconds to wait before retry 1 and retry 2 (timeout, transport error or 5xx only).
RETRY_DELAYS = (10.0, 30.0)
# Wall-clock cap on ONE attempt (connect plus the whole body). With 3 attempts, the retry sleeps and
# the pacing wait, a get_json call stays well under the 300 s provider job lease.
REQUEST_DEADLINE_CAP = 60.0

# Browser-like set that worked live (EVAL section 3). No x-nba-* headers and no "br": brotli is
# not installed, so advertising it would produce a body httpx cannot decode.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Referer": "https://www.nba.com/",
    "Origin": "https://www.nba.com",
    "Pragma": "no-cache",
    "Cache-Control": "no-cache",
}

_ENDPOINT_RE = re.compile(r"[a-z0-9]+")

# Clock, sleep and jitter are module attributes so tests can swap them (see reset_state()).
_monotonic = time.monotonic
_sleep = asyncio.sleep
_uniform = random.uniform
_last: float | None = None
_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()

# Created once at import: failures must accumulate across calls, not per call.
nba_stats_breaker = CircuitBreaker(
    "nba_stats",
    failure_threshold=settings.nba_stats_breaker_failures,
    cooldown_seconds=settings.nba_stats_breaker_cooldown_seconds,
)


class StatsNbaBlocked(ProviderTransientError):
    """HTTP 403: the host refused us. Transient (the block may lift) but never retried here."""


def reset_state() -> None:
    """Forget pacing history and close the breaker (used by test fixtures)."""
    global _last
    _last = None
    nba_stats_breaker.record_success()


def _lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _locks.get(loop)
    if lock is None:
        lock = _locks[loop] = asyncio.Lock()
    return lock


class _Fetched:
    def __init__(self, status_code: int, content: bytes, too_large: bool):
        self.status_code, self.content, self.too_large = status_code, content, too_large


async def _fetch(client: httpx.AsyncClient, url: str, params: dict) -> _Fetched:
    """GET with the body capped while it is being read, not after.

    Only a 200 body is read; for every other status the body is dropped unread, so an error page
    can neither be echoed nor cost bandwidth.
    """
    timeout = httpx.Timeout(
        connect=float(settings.nba_stats_connect_timeout_seconds),
        read=float(settings.nba_stats_read_timeout_seconds),
        write=10.0,
        pool=10.0,
    )
    async with client.stream(
        "GET", url, params=params, headers=HEADERS, timeout=timeout, follow_redirects=False
    ) as response:
        if response.status_code != 200:
            return _Fetched(response.status_code, b"", False)
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            return _Fetched(200, b"", True)
        buf = bytearray()
        async for chunk in response.aiter_bytes():
            buf.extend(chunk)
            if len(buf) > MAX_BODY_BYTES:
                return _Fetched(200, b"", True)
        return _Fetched(200, bytes(buf), False)


def _attempt_deadline() -> float:
    """Seconds one attempt may take in total: connect plus two read windows, capped."""
    wanted = float(settings.nba_stats_connect_timeout_seconds) + 2.0 * float(settings.nba_stats_read_timeout_seconds)
    return min(wanted, REQUEST_DEADLINE_CAP)


async def _pace() -> None:
    """Wait until min interval plus jitter has passed since the previous response."""
    if _last is None:
        return
    required = float(settings.nba_stats_min_interval_seconds) + _uniform(
        0.0, float(settings.nba_stats_jitter_seconds)
    )
    wait = required - (_monotonic() - _last)
    if wait > 0:
        await _sleep(wait)


def _decode(response: _Fetched, endpoint: str) -> dict:
    if response.too_large:
        raise ValueError("stats.nba.com response too large")
    try:
        data = json.loads(response.content)
    except Exception:
        raise ValueError(f"stats.nba.com returned an unreadable response ({endpoint})") from None
    if not isinstance(data, dict) or not (
        isinstance(data.get("resultSets"), list) or isinstance(data.get("resultSet"), dict)
    ):
        raise ValueError(f"stats.nba.com response has no resultSets ({endpoint})")
    return data


async def get_json(
    endpoint: str,
    params: dict,
    *,
    client: httpx.AsyncClient | None = None,
    request_context=None,
) -> dict:
    """GET https://stats.nba.com/stats/<endpoint> and return the decoded JSON object.

    Raises ValueError for anything that is a bug or a bad payload (never retried),
    ProviderThrottled for 429, StatsNbaBlocked for 403 and ProviderTransientError for
    timeouts, transport errors, 5xx and an open breaker.
    """
    global _last
    if not isinstance(endpoint, str) or not _ENDPOINT_RE.fullmatch(endpoint):
        raise ValueError("invalid stats.nba.com endpoint")
    if not isinstance(params, dict) or any(
        not isinstance(k, str) or isinstance(v, bool) or not isinstance(v, (str, int))
        for k, v in params.items()
    ):
        raise ValueError("invalid stats.nba.com parameters")
    url = f"{BASE}{endpoint}"
    before = getattr(request_context, "before_request", None)
    if before is not None:
        await before(0)
    if client is None:
        async with httpx.AsyncClient() as own:
            return await get_json(endpoint, params, client=own, request_context=None)

    async with _lock():
        for attempt in range(len(RETRY_DELAYS) + 1):
            if nba_stats_breaker.is_open():
                raise ProviderTransientError("stats.nba.com circuit open")
            await _pace()
            try:
                async with asyncio.timeout(_attempt_deadline()):
                    response = await _fetch(client, url, params)
            except (httpx.TimeoutException, httpx.TransportError, TimeoutError):
                _last = _monotonic()
                nba_stats_breaker.record_failure()
                failure = ProviderTransientError(f"stats.nba.com timeout (possible block): {endpoint}")
                if nba_stats_breaker.is_open():
                    raise failure from None
            else:
                _last = _monotonic()
                status = response.status_code
                if status == 200:
                    nba_stats_breaker.record_success()
                    return _decode(response, endpoint)
                if status == 403:
                    nba_stats_breaker.record_failure()  # the other block signal besides a hang
                    raise StatsNbaBlocked(f"stats.nba.com blocked the request (HTTP 403): {endpoint}")
                if status == 429:
                    raise ProviderThrottled(f"stats.nba.com throttled (HTTP 429): {endpoint}")
                if 300 <= status < 400:
                    raise ValueError(f"stats.nba.com unexpected redirect (HTTP {status}): {endpoint}")
                if status < 500:
                    raise ValueError(f"stats.nba.com rejected the request (HTTP {status}): {endpoint}")
                failure = ProviderTransientError(f"stats.nba.com server error (HTTP {status}): {endpoint}")
            if attempt >= len(RETRY_DELAYS):
                raise failure from None
            await _sleep(RETRY_DELAYS[attempt])
    raise AssertionError("unreachable")  # pragma: no cover
