"""Live (in-play) quotes for a started game from The Odds API (Phase 10, plan 03).

Rules this module keeps:
- On demand only (D-03). A fetch happens when get_live_quote(s) is called and never on a timer.
  The one retained result is a per-sport display reuse entry (user decision "Reuse for display"):
  display reads inside live_display_reuse_seconds share one response. A Place read
  (require_fresh=True) never reads that entry and never joins another caller's fetch.
- The Odds API is the only live odds source (D-01, 10-LIVE-DECISIONS.md). No other odds source
  exists here, whatever the settings say.
- The read path is upstream_client direct. It never uses the pregame odds fetchers or caches, and
  it never returns a last-known value after an error.
- Freshness is judged per market, at the moment of use, by assert_market_live (D-02).
- The monthly credit cap is read from the provider's own account-wide usage header and fails
  closed. There is no local spend counter.
"""
import asyncio
import logging
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from src.config import settings
from src.core import live_odds
from src.core.live_odds import LiveLimits, MARKETS, SOURCE_ODDS_API
from src.core.resilience import (
    CircuitBreaker,
    RetryPolicy,
    odds_live_policy,
    raise_for_status_redacted,
    redact_secrets,
    redact_url,
    retry_with_backoff,
)
from src.core.upstream import upstream_client
from src.data import odds
from src.data.schemas_odds import validate_odds_events

logger = logging.getLogger("nfl_live.data.live_quotes")

PROVIDER = "live_odds_api"
ODDS_API_LIVE_FETCH_COST = 3  # three markets x one pinned bookmaker

# Dedicated breaker: only the PAID data call uses it. The free probe never touches a breaker, and
# the shared pregame breaker is never referenced here.
live_odds_breaker = CircuitBreaker(
    "live_odds_api",
    settings.odds_circuit_breaker_threshold,
    settings.odds_circuit_breaker_cooldown_seconds,
)

# Normalized key -> canonical normalized key. This is data: extend it by adding ONE row when a
# real mismatch shows in the server log. Do not add an entry from memory without a real
# observed name.
LIVE_TEAM_ALIASES: dict[str, str] = {
    # reported in plan review 2026-11-03; confirm against a real response in plan 10-10 item 5
    "laclippers": "losangelesclippers",
}

# Shared single-flight map (display reads only) and the display reuse entry (one per sport).
_in_flight: dict[str, asyncio.Task] = {}
_display_reuse: dict[str, tuple[list, datetime]] = {}

# Probe and paid fetch run under this lock so concurrent Places cannot all pass the same probe
# reading. It covers ONE process only; a second server process would need a shared lock, which
# this phase does not add.
_paid_fetch_lock = asyncio.Lock()


@dataclass
class LiveQuoteResult:
    status: str  # "ok" | "not_offered" | "failed"
    quote: Optional[dict]
    source: Optional[str]
    reason: Optional[str]


class LiveQuoteError(Exception):
    """Raised by assert_market_live. Codes: live_unavailable, live_off, live_stale."""

    def __init__(self, code: str, message: str = ""):
        self.code = code
        self.message = message or code
        super().__init__(f"{code}: {self.message}")


def limits_from_settings() -> LiveLimits:
    """The only place settings become freshness limits."""
    return LiveLimits(
        odds_api=timedelta(seconds=settings.live_max_age_odds_api_seconds),
        max_future_skew=timedelta(seconds=settings.live_clock_skew_tolerance_seconds),
    )


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _live_team_key(name: Optional[str]) -> str:
    if not name:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(name))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    k = re.sub(r"[^a-z0-9]", "", stripped.lower())
    k = odds.TEAM_ALIASES.get(k, k)
    return LIVE_TEAM_ALIASES.get(k, k)


_USED_RE = re.compile(r"^\d+(\.\d+)?$")


def _parse_requests_used(value: Any) -> Optional[float]:
    """Plain non-negative number as text -> float; anything else (missing, 'abc', '-5', 'nan',
    'inf', '1e9') -> None."""
    if value is None:
        return None
    text = str(value).strip()
    if not _USED_RE.match(text):
        return None
    number = float(text)
    return number if math.isfinite(number) else None


def _fetch_policy() -> RetryPolicy:
    """One attempt only: each Odds API attempt costs credits."""
    return RetryPolicy(max_retries=0, base_delay=0, timeout=odds_live_policy().timeout)


async def _quota_allows_fetch() -> bool:
    """Fail-closed account-wide cap from the provider's x-requests-used header.

    The free /sports probe passes NO breaker to retry_with_backoff: a succeeding probe must never
    reset the failure count of a failing paid call, and probe failures are not paid failures.
    """
    cap = settings.live_odds_api_credit_cap_per_month
    if cap <= 0:
        logger.warning("live betting closed: credit cap is 0 or below")
        return False
    if live_odds_breaker.is_open():
        logger.warning("live betting closed: live circuit breaker is open")
        return False

    url = f"{settings.odds_api_base_url}/sports"
    params = {"apiKey": settings.odds_api_key}
    policy = _fetch_policy()

    async def probe():
        async with upstream_client(timeout=policy.timeout, provider=PROVIDER) as client:
            response = await client.get(url, params=params)
            raise_for_status_redacted(response)
            return response.headers

    try:
        headers = await retry_with_backoff(probe, policy, source="live_odds_api_quota")
    except Exception as exc:
        logger.error(
            "live betting closed: quota probe failed for %s (%s)",
            redact_url(url), redact_secrets(str(exc)),
        )
        return False

    used = _parse_requests_used(headers.get("x-requests-used"))
    if used is None:
        logger.warning("live betting closed: quota header missing or unparseable")
        return False
    logger.debug(
        "odds api usage: used=%s remaining=%s last=%s",
        used, headers.get("x-requests-remaining"), headers.get("x-requests-last"),
    )
    if used + ODDS_API_LIVE_FETCH_COST > cap:
        logger.warning("live betting closed: credit cap reached (used %s of cap %s)", used, cap)
        return False
    return True


async def _fetch_odds_api_sport(sport: str, now: Optional[datetime] = None):
    """The ONLY Odds API data fetch: one request per sport. Returns (status, payload) where
    payload is (events, fetched_at) on "ok"."""
    if not settings.odds_api_key:
        return "not_offered", None
    sport_key = odds.SPORT_KEY_MAP.get(sport)
    if not sport_key:
        return "not_offered", None

    url = f"{settings.odds_api_base_url}/sports/{sport_key}/odds"
    params = {
        "apiKey": settings.odds_api_key,
        "bookmakers": settings.live_odds_api_bookmaker,
        "markets": "h2h,spreads,totals",
        "oddsFormat": "american",
    }
    policy = _fetch_policy()

    async def fetch():
        async with upstream_client(timeout=policy.timeout, provider=PROVIDER) as client:
            response = await client.get(url, params=params)
            raise_for_status_redacted(response)
            return response.json()

    try:
        async with _paid_fetch_lock:
            if not await _quota_allows_fetch():
                return "failed", None
            events = await retry_with_backoff(
                fetch, policy, breaker=live_odds_breaker, source="live_odds_api",
            )
        validate_odds_events(events)
    except Exception as exc:
        logger.error(
            "live odds fetch failed for %s (%s)", redact_url(url), redact_secrets(str(exc)),
        )
        return "failed", None

    fetched_at = now if now is not None else _utcnow()
    return "ok", (events, fetched_at)


def _to_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _quote_for_game(events: list, game: dict, now: datetime, fetched_at: datetime, game_id: str = "?"):
    """Pure per-game step returning (status, quote, reason). Does not mutate `events`."""
    home_raw = (game.get("homeTeam") or {}).get("name")
    away_raw = (game.get("awayTeam") or {}).get("name")
    home_key, away_key = _live_team_key(home_raw), _live_team_key(away_raw)

    candidates = [
        e for e in events
        if _live_team_key(e.get("home_team")) == home_key
        and _live_team_key(e.get("away_team")) == away_key
    ]
    if not candidates:
        logger.warning(
            "live odds: no Odds API event matched game %s (home %r -> %r, away %r -> %r); "
            "add a LIVE_TEAM_ALIASES row if the names differ",
            game_id, home_raw, home_key, away_raw, away_key,
        )
        return "not_offered", None, "team_unmatched"

    if len(candidates) == 1:
        event = candidates[0]
    else:
        target = odds._parse_iso(game.get("startTime"))
        deltas = []
        for cand in candidates:
            dt = odds._parse_iso(cand.get("commence_time"))
            deltas.append(abs((dt - target).total_seconds()) if (dt and target) else math.inf)
        best = min(deltas)
        if target is None or best == math.inf or deltas.count(best) > 1:
            return "not_offered", None, "ambiguous_match"
        event = candidates[deltas.index(best)]

    try:
        commence = odds._parse_iso(event.get("commence_time"))
        if commence is None:
            return "not_offered", None, "not_in_play"
        commence_naive = commence.astimezone(timezone.utc).replace(tzinfo=None)
        now_naive = now.astimezone(timezone.utc).replace(tzinfo=None) if now.tzinfo else now
        if commence_naive > now_naive:
            return "not_offered", None, "not_in_play"
    except (TypeError, ValueError, OverflowError, AttributeError):
        return "not_offered", None, "not_in_play"

    quote = live_odds.parse_odds_api_live_event(
        event, home_key, away_key, settings.live_odds_api_bookmaker, _live_team_key,
    )
    if quote is None:
        return "not_offered", None, "no_line"

    last_update = quote.pop("market_last_update", {})
    quote["fetched_at"] = fetched_at
    quote["as_of"] = {
        m: live_odds.derive_as_of(SOURCE_ODDS_API, last_update.get(m)) for m in MARKETS
    }
    return "ok", quote, None


async def _single_flight(key: str, factory):
    """Display reads only: join an overlapping fetch. The shared task is shielded so one waiter
    being cancelled never cancels it for the others; the key is removed by the done callback."""
    task = _in_flight.get(key)
    if task is None:
        task = asyncio.ensure_future(factory())
        _in_flight[key] = task

        def finished(done):
            if _in_flight.get(key) is done:
                _in_flight.pop(key, None)

        task.add_done_callback(finished)
    return await asyncio.shield(task)


async def _fetch_and_record(sport: str, now: datetime):
    """Fetch once, then write or delete the display reuse entry. Never raises."""
    try:
        status, payload = await _fetch_odds_api_sport(sport, now)
    except Exception as exc:  # defensive: the fetcher already catches, this keeps tasks clean
        logger.error("live odds fetch crashed (%s)", redact_secrets(str(exc)))
        status, payload = "failed", None
    if status == "ok":
        _display_reuse[sport] = (payload[0], payload[1])
    else:
        _display_reuse.pop(sport, None)
    return status, payload


async def get_live_quotes(
    sport: str, games: dict, *, now: Optional[datetime] = None, require_fresh: bool = False,
) -> dict:
    """One Odds API data request at most for the sport, matched against every game."""
    now = _to_naive_utc(now) if now is not None else _utcnow()

    def everyone(status, reason):
        return {gid: LiveQuoteResult(status, None, None, reason) for gid in games}

    enabled = [s.strip() for s in (settings.live_sports or "").split(",") if s.strip()]
    if sport not in enabled:
        return everyone("not_offered", "sport_not_enabled")

    order = [s.strip() for s in (settings.live_source_order or "").split(",") if s.strip()]
    for name in order:
        if name != "odds_api":
            logger.warning("live_source_order entry %r ignored: only odds_api is a live source", name)
    if "odds_api" not in order:
        return everyone("not_offered", "no_source")
    if settings.live_espn_enabled:
        logger.warning("live_espn_enabled is set but no other live source exists; ignoring it")

    entry = None
    window = settings.live_display_reuse_seconds
    if not require_fresh and window > 0:
        cached = _display_reuse.get(sport)
        if cached is not None and 0 <= (now - cached[1]).total_seconds() <= window:
            entry = cached

    if entry is not None:
        status, payload = "ok", entry
    elif require_fresh:
        status, payload = await _fetch_and_record(sport, now)
    else:
        status, payload = await _single_flight(f"odds_api:{sport}", lambda: _fetch_and_record(sport, now))

    if status == "failed":
        return everyone("failed", "fetch_failed")
    if status != "ok":
        return everyone("not_offered", "no_line")

    events, fetched_at = payload
    results = {}
    for gid, game in games.items():
        st, quote, reason = _quote_for_game(events, game, now, fetched_at, gid)
        if st == "ok":
            results[gid] = LiveQuoteResult("ok", quote, quote["source"], None)
        else:
            results[gid] = LiveQuoteResult("not_offered", None, None, reason)
    return results


async def get_live_quote(
    sport: str, game_id: str, game: dict, *, now: Optional[datetime] = None, require_fresh: bool = False,
) -> LiveQuoteResult:
    results = await get_live_quotes(sport, {game_id: game}, now=now, require_fresh=require_fresh)
    return results[game_id]


def assert_market_live(quote: dict, market: str, now: datetime) -> None:
    """Raise LiveQuoteError live_off (market closed) or live_stale (too old); else return None."""
    if market not in MARKETS or not live_odds.assert_market_open(quote, market):
        raise LiveQuoteError("live_off", f"{market} is not open")
    as_of = (quote.get("as_of") or {}).get(market)
    limits = limits_from_settings()
    if as_of is not None and as_of > now:
        gap = (as_of - now).total_seconds()
        message = "live quote %s as_of is %.1fs ahead of server clock"
        if gap > limits.max_future_skew.total_seconds():
            logger.warning(message, market, gap)
        else:
            logger.info(message, market, gap)
    if not live_odds.is_quote_fresh(quote.get("source"), as_of, now, limits):
        raise LiveQuoteError("live_stale", f"{market} line is too old")
