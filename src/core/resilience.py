"""Shared resilience utilities for hardening upstream HTTP calls (ESPN, The Odds API).

Used by src/data/nfl.py, src/data/nba.py, src/data/odds.py, and src/data/features.py (Phase
03.1 — Data Pipeline Hardening). Provides:
  - RetryPolicy / retry_with_backoff: retry transient failures (timeouts, connection errors,
    5xx) with exponential backoff; never retries 4xx.
  - CircuitBreaker: per-upstream-source consecutive-failure tracker with a cooldown window.
  - FreshOrStaleCache: TTL cache with a non-expiring last-known-good fallback tier, so callers
    can degrade gracefully (serve stale data flagged `is_stale`) instead of erroring out.
  - redact_url: masks API-key-shaped query values before a URL is logged.
"""

import asyncio
from collections import OrderedDict
import copy
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Generic, Optional, TypeVar

import httpx

from src.config import settings

logger = logging.getLogger("nfl_live.resilience")

T = TypeVar("T")

# sig/jwt and the X-Amz-* values sign short-lived release-asset URLs (GitHub redirects).
_SECRET_PARAM_RE = re.compile(
    r"(?i)\b(apiKey|api_key|key|token|secret|sig|jwt|X-Amz-Signature|X-Amz-Credential"
    r"|X-Amz-Security-Token)=([^&\s]+)")


_HEADER_CRED_RE = re.compile(
    r"(?i)\b(proxy-authorization|authorization|x-api-key|api-key|x-auth-token)(\s*[:=]\s*)[^\r\n,;]*"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{4,}")
_BASIC_RE = re.compile(r"(?i)\bBasic\s+(?=[A-Za-z0-9+/=]*[0-9+/=])[A-Za-z0-9+/=]{8,}")


def _redact_header_credentials(text: str) -> str:
    text = _HEADER_CRED_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
    text = _BEARER_RE.sub("***", text)
    return _BASIC_RE.sub("***", text)


def redact_url(url: str) -> str:
    """Mask likely secret query-param values before a URL is logged."""
    return _SECRET_PARAM_RE.sub(lambda m: f"{m.group(1)}=***", url)


def redact_secrets(text: str) -> str:
    """Mask secret query values, the configured Odds API key and header credentials (Authorization,
    x-api-key, Bearer/Basic tokens) wherever they appear in text."""
    text = redact_url(text)
    key = getattr(settings, "odds_api_key", None)
    if key:
        text = text.replace(key, "***")
    sr_key = getattr(settings, "sportradar_api_key", None)
    if isinstance(sr_key, str) and len(sr_key) >= 8:
        text = text.replace(sr_key, "***")
    return _redact_header_credentials(text)


class _RedactSecretsFilter(logging.Filter):
    """httpx logs `HTTP Request: GET <full url>` at INFO; mask secrets in those lines."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        redacted = redact_secrets(message)
        if redacted != message:
            record.msg, record.args = redacted, None
        return True


logging.getLogger("httpx").addFilter(_RedactSecretsFilter())


def raise_for_status_redacted(response: httpx.Response) -> None:
    """`response.raise_for_status()` whose error never carries the request URL's secrets.

    httpx puts the full URL (including `apiKey=`) in the HTTPStatusError message and on its
    `.request`. On a non-2xx this raises an equivalent HTTPStatusError (same status code, so
    retry classification is unchanged) built from a redacted request, with no chained cause.
    """
    try:
        response.raise_for_status()
        return
    except httpx.HTTPStatusError as caught:
        original = caught
    request = httpx.Request(original.request.method, redact_url(str(original.request.url)))
    safe_response = httpx.Response(original.response.status_code, request=request)
    message = redact_secrets(str(original))
    raise httpx.HTTPStatusError(message, request=request, response=safe_response) from None


class NoStaleCopyError(LookupError):
    """A reader was asked for its saved copy only (stale_only=True) and holds none."""


class CircuitBreakerOpenError(Exception):
    """Raised when a call is skipped because the circuit breaker is open."""

    def __init__(self, source: str):
        self.source = source
        super().__init__(f"Circuit breaker open for '{source}' - skipping call")


class CircuitBreaker:
    """Per-source consecutive-failure tracker with a cooldown window.

    Not thread-safe across processes (this app runs as a single uvicorn process) - a plain
    instance attribute is sufficient, matching the module-level-singleton pattern used
    elsewhere in this codebase (e.g. the TTLCache instances in main.py).
    """

    def __init__(
        self, name: str, failure_threshold: int, cooldown_seconds: int,
        refusal_cooldown_seconds: Optional[int] = None,
    ):
        self.name = name
        self.failure_threshold = failure_threshold
        self.cooldown = timedelta(seconds=cooldown_seconds)
        self.refusal_cooldown = (
            timedelta(seconds=refusal_cooldown_seconds) if refusal_cooldown_seconds is not None else None
        )
        self._trip_cooldown = self.cooldown
        self._failures = 0
        self._tripped_at: Optional[datetime] = None

    def is_open(self) -> bool:
        if self._tripped_at is None:
            return False
        if datetime.now(timezone.utc) - self._tripped_at < self._trip_cooldown:
            return True
        # Cooldown expired - reset and allow a new attempt through.
        self._failures = 0
        self._tripped_at = None
        self._trip_cooldown = self.cooldown
        return False

    def record_success(self) -> None:
        self._failures = 0
        self._tripped_at = None
        self._trip_cooldown = self.cooldown

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.failure_threshold and self._tripped_at is None:
            self._tripped_at = datetime.now(timezone.utc)
            logger.error(
                "Circuit breaker OPEN for '%s' after %d consecutive failures (cooldown %ds)",
                self.name, self._failures, self.cooldown.total_seconds(),
            )

    def record_refusal(self) -> None:
        """Open immediately for the (longer) refusal cooldown; used for upstream 401/403."""
        self._tripped_at = datetime.now(timezone.utc)
        self._trip_cooldown = self.refusal_cooldown or self.cooldown
        self._failures = self.failure_threshold
        logger.warning(
            "Circuit breaker OPEN for '%s' after upstream refusal (cooldown %ds)",
            self.name, self._trip_cooldown.total_seconds(),
        )


@dataclass
class RetryPolicy:
    max_retries: int
    base_delay: float
    timeout: float


def espn_live_policy() -> RetryPolicy:
    """Policy for user-facing request-path calls to ESPN (free, unlimited API)."""
    return RetryPolicy(
        max_retries=settings.espn_retry_max_attempts_live,
        base_delay=settings.espn_retry_base_delay_seconds,
        timeout=settings.upstream_timeout_seconds,
    )


def espn_background_policy() -> RetryPolicy:
    """Policy for non-user-blocking background callers (e.g. future scheduled jobs) - more
    patient than the live-request-path policy since no user is waiting."""
    return RetryPolicy(
        max_retries=settings.espn_retry_max_attempts_background,
        base_delay=settings.espn_retry_base_delay_seconds,
        timeout=settings.upstream_timeout_seconds,
    )


def odds_live_policy() -> RetryPolicy:
    """Policy for user-facing request-path calls to The Odds API (paid, rate-limited) - more
    conservative than ESPN's policy to avoid burning through quota."""
    return RetryPolicy(
        max_retries=settings.odds_retry_max_attempts_live,
        base_delay=settings.odds_retry_base_delay_seconds,
        timeout=settings.upstream_timeout_seconds,
    )


def odds_background_policy() -> RetryPolicy:
    """Policy for non-user-blocking background callers to The Odds API."""
    return RetryPolicy(
        max_retries=settings.odds_retry_max_attempts_background,
        base_delay=settings.odds_retry_base_delay_seconds,
        timeout=settings.upstream_timeout_seconds,
    )


# Shared per-upstream-source circuit breakers. Import and reuse these singletons from
# src/data/nfl.py, src/data/nba.py, src/data/odds.py, src/data/features.py - do not construct
# new CircuitBreaker instances per call site, or failures won't accumulate correctly.
espn_circuit_breaker = CircuitBreaker(
    "espn", settings.espn_circuit_breaker_threshold, settings.espn_circuit_breaker_cooldown_seconds,
    refusal_cooldown_seconds=settings.espn_refusal_cooldown_seconds,
)
odds_circuit_breaker = CircuitBreaker(
    "odds_api", settings.odds_circuit_breaker_threshold, settings.odds_circuit_breaker_cooldown_seconds,
)


async def retry_with_backoff(
    fn: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    breaker: Optional[CircuitBreaker] = None,
    source: str = "unknown",
) -> T:
    """Call `fn` with exponential backoff retry on timeouts/connection errors/5xx.

    Never retries 4xx (client/auth errors won't be fixed by retrying). If `breaker` is given and
    open, raises CircuitBreakerOpenError immediately without calling `fn`. Records success/failure
    on the breaker so repeated failures trip it and a successful call resets it.
    """
    if breaker is not None and breaker.is_open():
        raise CircuitBreakerOpenError(source)

    attempt = 0
    while True:
        try:
            result = await fn()
            if breaker is not None:
                breaker.record_success()
            return result
        except (httpx.TimeoutException, httpx.ConnectError) as caught:
            exc = caught
            retryable = True
        except httpx.HTTPStatusError as caught:
            exc = caught
            retryable = exc.response.status_code >= 500

        if retryable and attempt < policy.max_retries:
            delay = policy.base_delay * (2 ** attempt)
            logger.warning(
                "'%s' call failed (%s), retrying in %.1fs (attempt %d/%d)",
                source, type(exc).__name__, delay, attempt + 1, policy.max_retries,
            )
            await asyncio.sleep(delay)
            attempt += 1
            continue

        if breaker is not None:
            if (
                breaker.refusal_cooldown is not None
                and settings.live_fallback_enabled
                and isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code in (401, 403)
            ):
                breaker.record_refusal()
            else:
                breaker.record_failure()
        logger.error("'%s' call failed permanently: %s", source, redact_secrets(str(exc)))
        raise exc


class FreshOrStaleCache(Generic[T]):
    """TTL cache with a non-expiring last-known-good fallback tier.

    `store()` writes to both tiers. `get_fresh()` only returns a value within `ttl_seconds` of
    being stored. `get_stale()` always returns the last stored value regardless of age (None if
    nothing was ever stored), with `is_stale: True` merged in if the value is a dict. Use
    `get_stale()` only when a fetch has already failed and the caller has decided to degrade
    gracefully rather than error out - never substitute it for `get_fresh()`.
    """

    def __init__(self, ttl_seconds: int, maxsize: int = 1024):
        if maxsize < 1:
            raise ValueError("maxsize must be positive")
        self.maxsize = maxsize
        self.ttl_seconds = ttl_seconds
        self._fresh: dict[str, tuple[T, datetime]] = {}
        self._last_known: dict[str, T] = OrderedDict()

    def store(self, key: str, value: T) -> None:
        self._fresh[key] = (value, datetime.now(timezone.utc))
        self._last_known.pop(key, None)
        self._last_known[key] = value  # re-insert so the oldest-written key is evicted first
        while len(self._last_known) > self.maxsize:
            oldest = next(iter(self._last_known))
            self._last_known.pop(oldest)
            self._fresh.pop(oldest, None)

    def discard(self, key: str) -> None:
        """Drop `key` from both tiers (no-op if absent)."""
        self._fresh.pop(key, None)
        self._last_known.pop(key, None)

    def get_fresh(self, key: str) -> Optional[T]:
        entry = self._fresh.get(key)
        if entry is None:
            return None
        value, stored_at = entry
        if datetime.now(timezone.utc) - stored_at >= timedelta(seconds=self.ttl_seconds):
            return None
        return value

    def get_stale(self, key: str) -> Optional[T]:
        value = self._last_known.get(key)
        if value is None:
            return None
        value = copy.deepcopy(value)
        if isinstance(value, dict):
            value["is_stale"] = True
        return value
