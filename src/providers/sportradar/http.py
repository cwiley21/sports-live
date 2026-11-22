"""Sportradar NBA v8 HTTP layer: header-only auth, budget before spacing, strict status mapping."""
from __future__ import annotations

import asyncio
import json
import re
import time
import weakref

import httpx

from src.config.settings import settings
from src.providers.base import ProviderThrottled, ProviderTransientError

AUTH_REJECTED_PREFIX = "Sportradar rejected the key"
MAX_BODY_BYTES = 5_000_000
REQUEST_TIMEOUT = 20.0

_PATH_RE = re.compile(r"^[A-Za-z0-9/_.\-]+$")
_monotonic = time.monotonic
_sleep = asyncio.sleep
_last: float | None = None
_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


class SportradarAuthError(Exception):
    """Key missing, rejected or expired. Not transient: no fallback, no retry."""


class SportradarQuotaError(Exception):
    """Sportradar reports the trial quota is exhausted."""


class SportradarNotFound(ValueError):
    """HTTP 404. A ValueError (not transient) so existing callers keep failing on it."""


def _lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _locks.get(loop)
    if lock is None:
        lock = _locks[loop] = asyncio.Lock()
    return lock


def build_url(path: str) -> str:
    if (
        not isinstance(path, str)
        or not path
        or ".." in path
        or not _PATH_RE.match(path)
    ):
        raise ValueError("invalid sportradar path")
    base = str(settings.sportradar_base_url).rstrip("/")
    return f"{base}/{settings.sportradar_access_level}/v8/en/{path.lstrip('/')}"


def _is_quota(response) -> bool:
    try:
        body = response.json()
        text = body.get("message", "") if isinstance(body, dict) else ""
        return "quota" in str(text).lower()
    except Exception:
        return False


def _forbidden_reason(response) -> str:
    """Classify a 403: 'qps', 'rate' (quota) or 'auth'.

    Sportradar's gateway has historically answered rate problems with 403 and a body or error
    code such as "Developer Over Qps" / "Developer Over Rate". That shape is unverified for this
    trial, so only an explicit over-qps / over-rate / quota signal is reclassified; every other
    403 stays a key rejection. Only the first 2 KB are read and nothing from them is echoed.
    """
    try:
        parts = [response.headers.get("x-mashery-error-code", ""), response.text[:2048]]
    except Exception:
        return "auth"
    text = " ".join(str(p) for p in parts).lower().replace("_", " ")
    if "over qps" in text:
        return "qps"
    if "over rate" in text or "quota" in text:
        return "rate"
    return "auth"


class _Fetched:
    """Status, headers and an at-most-capped body (decoded bytes) of one response."""

    def __init__(self, status_code: int, headers, content: bytes, too_large: bool):
        self.status_code, self.headers, self.content, self.too_large = (
            status_code, headers, content, too_large)

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.content)


async def _fetch(client, url: str, key: str) -> _Fetched:
    """GET with the body capped at MAX_BODY_BYTES while reading, not after.

    Streams when the client supports it (httpx clients and the pooled wrapper): a declared
    Content-Length over the cap stops before any body is read, and the decoded stream stops as
    soon as it passes the cap. Clients with only .get() fall back to a full read.
    """
    kwargs = {"headers": {"x-api-key": key, "Accept": "application/json"},
              "timeout": REQUEST_TIMEOUT, "follow_redirects": False}
    if not hasattr(client, "stream"):
        response = await client.get(url, **kwargs)
        body = response.content
        return _Fetched(response.status_code, response.headers, body[:MAX_BODY_BYTES + 1],
                        len(body) > MAX_BODY_BYTES)
    async with client.stream("GET", url, **kwargs) as response:
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            return _Fetched(response.status_code, response.headers, b"", True)
        buf = bytearray()
        async for chunk in response.aiter_bytes():
            buf.extend(chunk)
            if len(buf) > MAX_BODY_BYTES:
                return _Fetched(response.status_code, response.headers, bytes(buf), True)
        return _Fetched(response.status_code, response.headers, bytes(buf), False)


async def get_json(client, path: str, *, request_context) -> dict:
    global _last
    key = settings.sportradar_api_key
    if not key:
        raise SportradarAuthError("Sportradar no key configured")
    url = build_url(path)
    interval = float(settings.sportradar_min_interval_seconds)
    async with _lock():
        await request_context.before_request(1)
        if _last is not None:
            wait = interval - (_monotonic() - _last)
            if wait > 0:
                await _sleep(wait)
        try:
            response = await _fetch(client, url, key)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            _last = _monotonic()
            raise ProviderTransientError(
                f"sportradar transport failure: {type(exc).__name__}"
            ) from None
        _last = _monotonic()
    status = response.status_code
    if status == 403:
        reason = _forbidden_reason(response)
        if reason == "qps":
            raise ProviderThrottled("sportradar throttled (HTTP 403 over qps)")
        if reason == "rate":
            raise SportradarQuotaError("Sportradar quota exhausted (HTTP 403)")
    if status in (401, 403):
        raise SportradarAuthError(f"{AUTH_REJECTED_PREFIX} (HTTP {status})")
    if status == 429:
        if _is_quota(response):
            raise SportradarQuotaError("Sportradar quota exhausted")
        raise ProviderThrottled("sportradar throttled (HTTP 429)")
    if status == 404:
        raise SportradarNotFound(f"sportradar resource not found: {path}")
    if 300 <= status < 400:
        raise ValueError("unexpected redirect")
    if status >= 500:
        raise ProviderTransientError(f"sportradar server error (HTTP {status})")
    if status != 200:
        raise ValueError(f"sportradar unexpected status {status}")
    if response.too_large:
        raise ValueError("Sportradar response too large")
    try:
        data = response.json()
    except Exception:
        raise ValueError("Sportradar returned an unreadable response") from None
    if not isinstance(data, dict):
        raise ValueError("Sportradar returned an unreadable response")
    return data
