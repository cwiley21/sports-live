import httpx
from src.providers.espn import transport as espn_transport
from src.core.upstream import upstream_client, coalesce
from src.data.scoreboards import fetch_scoreboard
import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from src.config import settings
from src.data.schemas_odds import validate_odds_events, OddsDataError
from src.core.resilience import (
    retry_with_backoff,
    redact_url,
    redact_secrets,
    raise_for_status_redacted,
    espn_circuit_breaker,
    odds_circuit_breaker,
    espn_live_policy,
    espn_background_policy,
    odds_live_policy,
    odds_background_policy,
    FreshOrStaleCache,
)

logger = logging.getLogger("nfl_live.data.odds")

SPORT_KEY_MAP = {
    "nfl": "americanfootball_nfl",
    "nba": "basketball_nba",
    "mlb": "baseball_mlb",
}

# Normalized (lowercase, no spaces) name -> canonical name, so ESPN and Odds API naming agree.
TEAM_ALIASES = {
    "oaklandathletics": "athletics",
    "sacramentoathletics": "athletics",
    "athletics": "athletics",
    "ath": "athletics",
    "oak": "athletics",
}

_ESPN_URLS = {
    "nfl": (settings.espn_summary_url, settings.espn_scoreboard_url),
    "nba": (settings.espn_nba_summary_url, settings.espn_nba_scoreboard_url),
    "mlb": (settings.espn_mlb_summary_url, settings.espn_mlb_scoreboard_url),
}
_PLAYER_MARKETS = {
    "nfl": settings.odds_api_player_markets_nfl,
    "nba": settings.odds_api_player_markets_nba,
    "mlb": settings.odds_api_player_markets_mlb,
}

TEAM_NORMALIZATION = {
    "LA": "Los Angeles",
    "LAR": "Los Angeles Rams",
    "LAC": "Los Angeles Chargers",
    "LAL": "Los Angeles Lakers",
    "LAC": "Los Angeles Clippers",
    "NY": "New York",
    "NYJ": "New York Jets",
    "NYG": "New York Giants",
    "NYK": "New York Knicks",
}

_espn_odds_cache = FreshOrStaleCache(ttl_seconds=settings.odds_fetch_cache_ttl_seconds)
_odds_api_cache = FreshOrStaleCache(ttl_seconds=settings.odds_fetch_cache_ttl_seconds)
_events_cache = FreshOrStaleCache(ttl_seconds=settings.odds_fetch_cache_ttl_seconds)
_props_cache = FreshOrStaleCache(ttl_seconds=settings.odds_fetch_cache_ttl_seconds)
# The Odds API returns every game for a league/configuration in one response; cache that bulk
# payload rather than one entry per matchup.
_league_odds_cache = FreshOrStaleCache(ttl_seconds=settings.odds_fetch_cache_ttl_seconds, maxsize=16)

# User refresh throttle (D-30R-1): a user refresh forces a paid Odds API fetch at most once per
# (sport, game) per FORCED_REFRESH_FLOOR; other refreshes make no Odds API request
# (fetch_game_odds cache_only=True: a fresh matchup cache hit or the stored row).
FORCED_REFRESH_FLOOR = timedelta(minutes=15)
_forced_refresh_at: dict[tuple[str, str], datetime] = {}


def claim_forced_refresh(sport: str, game_id: str, now: Optional[datetime] = None) -> bool:
    """True (and record the claim) when no forced refresh of this game happened within the
    floor. The claim is taken before the fetch, so a failing upstream is not retried per click."""
    now = now or datetime.now(timezone.utc)
    for key in [k for k, t in _forced_refresh_at.items() if now - t >= FORCED_REFRESH_FLOOR]:
        del _forced_refresh_at[key]
    if (sport, game_id) in _forced_refresh_at:
        return False
    _forced_refresh_at[(sport, game_id)] = now
    return True


def _normalize_team_name(name: Optional[str]) -> str:
    if not name:
        return ""
    normalized = name.strip().lower()
    normalized = normalized.replace(" ", "")
    return TEAM_ALIASES.get(normalized, normalized)


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def pick_nearest_start(
    candidates: list[dict], target_iso: Optional[str], key: str = "commence_time"
) -> Optional[dict]:
    """Pick the candidate whose `key` time is closest to target_iso (first if no target)."""
    if not candidates:
        return None
    target = _parse_iso(target_iso)
    if target is None:
        return candidates[0]
    best = None
    best_delta = None
    for cand in candidates:
        dt = _parse_iso(cand.get(key))
        if dt is None:
            continue
        delta = abs((dt - target).total_seconds())
        if best_delta is None or delta < best_delta:
            best, best_delta = cand, delta
    return best if best is not None else candidates[0]


def _match_event(home_name: str, away_name: str, event: dict) -> bool:
    event_home = _normalize_team_name(event.get("home_team"))
    event_away = _normalize_team_name(event.get("away_team"))
    return event_home == _normalize_team_name(home_name) and event_away == _normalize_team_name(away_name)


def _american_to_prob(odds: Optional[int]) -> Optional[float]:
    if odds is None:
        return None
    try:
        odds_val = int(odds)
    except (TypeError, ValueError):
        return None
    if odds_val > 0:
        return round(100 / (odds_val + 100), 4)
    if odds_val < 0:
        return round(-odds_val / (-odds_val + 100), 4)
    return None


def _to_int(value: Optional[object]) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_float(value: Optional[object]) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pick_espn_odds(competition: dict) -> Optional[dict]:
    candidates = [
        competition.get("odds"),
        competition.get("pickcenter"),
        competition.get("pickCenter"),
    ]
    for entry in candidates:
        if isinstance(entry, list) and entry:
            return entry[0]
        if isinstance(entry, dict) and entry:
            return entry
    return None


def _parse_espn_details(details: Optional[str]) -> dict:
    if not details:
        return {}
    parsed: dict = {}
    spread_match = re.search(r"\b([A-Z]{2,4})\s*([+-]\d+(?:\.\d+)?)", details)
    if spread_match:
        parsed["spread_team"] = spread_match.group(1)
        parsed["spread"] = _to_float(spread_match.group(2))
    total_match = re.search(r"(?:O/U|Over/Under)\s*(\d+(?:\.\d+)?)", details, re.IGNORECASE)
    if total_match:
        parsed["total"] = _to_float(total_match.group(1))
    return parsed


def _extract_moneyline(odds_item: dict, side: str) -> Optional[int]:
    keys = [
        f"{side}MoneyLine",
        f"{side}Moneyline",
        f"{side}_moneyline",
        f"{side}TeamMoneyLine",
    ]
    for key in keys:
        value = odds_item.get(key)
        if value is not None:
            return _to_int(value)

    team_key = f"{side}TeamOdds"
    team_odds = odds_item.get(team_key)
    if isinstance(team_odds, dict):
        for key in ("moneyLine", "moneyline", "odds", "ml"):
            value = team_odds.get(key)
            if value is not None:
                return _to_int(value)
    return None


def _parse_line_value(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = re.sub(r"^[ouOU]", "", str(value)).strip()
    return _to_float(cleaned)


def _normalize_espn_odds(odds_item: dict, home_abbr: Optional[str], away_abbr: Optional[str]) -> dict:
    spread = _to_float(odds_item.get("spread"))
    total = _to_float(odds_item.get("overUnder") or odds_item.get("overunder"))
    details = odds_item.get("details") or odds_item.get("detail")
    parsed_details = _parse_espn_details(details)

    if spread is None and parsed_details.get("spread") is not None:
        parsed_spread = parsed_details.get("spread")
        spread_team = parsed_details.get("spread_team")
        if spread_team and home_abbr and spread_team.upper() == home_abbr.upper():
            spread = parsed_spread
        elif spread_team and away_abbr and spread_team.upper() == away_abbr.upper():
            spread = -parsed_spread
        else:
            spread = parsed_spread

    if total is None and parsed_details.get("total") is not None:
        total = parsed_details.get("total")

    home_ml_odds = _extract_moneyline(odds_item, "home")
    away_ml_odds = _extract_moneyline(odds_item, "away")

    moneyline = odds_item.get("moneyline") or {}
    if home_ml_odds is None:
        home_ml_odds = _to_int(moneyline.get("home", {}).get("close", {}).get("odds"))
    if away_ml_odds is None:
        away_ml_odds = _to_int(moneyline.get("away", {}).get("close", {}).get("odds"))

    spread_odds = _to_int(odds_item.get("spreadOdds"))
    point_spread = odds_item.get("pointSpread") or {}
    home_spread = point_spread.get("home", {}).get("close", {})
    away_spread = point_spread.get("away", {}).get("close", {})
    if spread is None:
        spread = _parse_line_value(home_spread.get("line"))
    if spread_odds is None:
        spread_odds = _to_int(home_spread.get("odds"))
    # The away side carries its own price (e.g. home -102 / away -118); None when absent.
    spread_away_odds = _to_int(away_spread.get("odds"))

    total_market = odds_item.get("total") or {}
    over_close = total_market.get("over", {}).get("close", {})
    under_close = total_market.get("under", {}).get("close", {})
    if total is None:
        total = _parse_line_value(over_close.get("line")) or _parse_line_value(under_close.get("line"))
    over_odds = _to_int(odds_item.get("overOdds")) or _to_int(over_close.get("odds"))
    under_odds = _to_int(odds_item.get("underOdds")) or _to_int(under_close.get("odds"))

    return {
        "home_ml_odds": home_ml_odds,
        "away_ml_odds": away_ml_odds,
        "home_ml_prob": _american_to_prob(home_ml_odds),
        "away_ml_prob": _american_to_prob(away_ml_odds),
        "spread": spread,
        "spread_odds": spread_odds,
        "spread_away_odds": spread_away_odds,
        "total": total,
        "over_odds": over_odds,
        "under_odds": under_odds,
        "source": "espn",
    }


@coalesce
async def fetch_espn_game_odds(
    game_id: str, sport: str, *, background: bool = False, force_refresh: bool = False
) -> Optional[dict]:
    """ESPN odds for one game. `force_refresh=True` bypasses both ESPN cache tiers (odds and the
    shared scoreboard payload) and raises on upstream failure instead of returning the
    last-known-good copy."""
    cache_key = f"{sport}:{game_id}"
    cached = _espn_odds_cache.get_fresh(cache_key)
    if cached is not None and not force_refresh:
        return cached

    urls = _ESPN_URLS.get(sport)
    if not urls:
        return None
    summary_url, scoreboard_url = urls
    policy = espn_background_policy() if background else espn_live_policy()

    async def _fetch_scoreboard() -> dict:
        return await fetch_scoreboard(scoreboard_url, policy.timeout, force_refresh=force_refresh)

    async def _fetch_summary() -> dict:
        return await espn_transport.get_json(
            summary_url, params={"event": game_id}, timeout=policy.timeout, client_factory=upstream_client
        )

    try:
        scoreboard_data = await retry_with_backoff(
            _fetch_scoreboard, policy, breaker=espn_circuit_breaker, source="espn"
        )

        competition = None
        for event in scoreboard_data.get("events", []):
            if event.get("id") == game_id:
                competition = event.get("competitions", [{}])[0]
                break

        odds_item = _pick_espn_odds(competition or {})

        if not odds_item:
            summary_data = await retry_with_backoff(
                _fetch_summary, policy, breaker=espn_circuit_breaker, source="espn"
            )
            competition = summary_data.get("header", {}).get("competitions", [{}])[0]
            odds_item = _pick_espn_odds(competition)

        if not odds_item:
            return None

        home_abbr = None
        away_abbr = None
        for comp in (competition or {}).get("competitors", []):
            team = comp.get("team", {})
            if comp.get("homeAway") == "home":
                home_abbr = team.get("abbreviation")
            else:
                away_abbr = team.get("abbreviation")

        payload = _normalize_espn_odds(odds_item, home_abbr, away_abbr)
        payload["fetched_at"] = datetime.now(timezone.utc).isoformat()
        payload["is_stale"] = False
        _espn_odds_cache.store(cache_key, payload)
        return payload
    except Exception as exc:
        if force_refresh:
            logger.error("ESPN odds refresh failed for %s:%s (%s)", sport, game_id, exc)
            raise
        logger.error("ESPN odds fetch failed for %s:%s (%s), falling back to stale cache", sport, game_id, exc)
        return _espn_odds_cache.get_stale(cache_key)


@coalesce
async def _fetch_league_odds(url, params, policy, force_refresh=False):
    """One Odds API request per league/configuration, shared by every matchup lookup."""
    key = repr((url, sorted(params.items())))
    cached = _league_odds_cache.get_fresh(key)
    if cached is not None and not force_refresh:
        return cached

    async def fetch():
        async with upstream_client(timeout=policy.timeout, provider="odds_api") as client:
            response = await client.get(url, params=params)
            raise_for_status_redacted(response)
            return response.json()

    events = await retry_with_backoff(fetch, policy, breaker=odds_circuit_breaker, source="odds_api")
    validate_odds_events(events)  # errors propagate and are never stored
    payload = {"events": events, "fetched_at": datetime.now(timezone.utc).isoformat()}
    _league_odds_cache.store(key, payload)
    return payload


@coalesce
async def fetch_game_odds(
    home_team: str,
    away_team: str,
    sport: str,
    *,
    background: bool = False,
    start_time: Optional[str] = None,
    force_refresh: bool = False,
    cache_only: bool = False,
) -> Optional[dict]:
    """Odds API lines for one matchup.

    `cache_only=True` never calls the Odds API: it returns a fresh matchup cache hit or None
    (non-forced NFL refresh clicks, D-30R-1).

    `force_refresh=True` (explicit user refresh) bypasses both cache tiers and any shared
    in-flight fetch, and raises on upstream failure instead of returning the last-known-good
    copy, so a stale payload is never presented as newly fetched.
    """
    if not settings.odds_api_key:
        return None

    sport_key = SPORT_KEY_MAP.get(sport)
    if not sport_key:
        return None

    cache_key = f"{sport}:{_normalize_team_name(home_team)}:{_normalize_team_name(away_team)}"
    if start_time:
        start_dt = _parse_iso(start_time)
        bucket = start_dt.strftime("%Y-%m-%dT%H") if start_dt else str(start_time)
        cache_key = f"{cache_key}:{bucket}"
    cached = _odds_api_cache.get_fresh(cache_key)
    if cached is not None and not force_refresh:
        return cached
    if cache_only:
        return None

    url = f"{settings.odds_api_base_url}/sports/{sport_key}/odds"
    params = {
        "apiKey": settings.odds_api_key,
        "regions": settings.odds_api_regions,
        "markets": settings.odds_api_markets,
        "oddsFormat": "american",
    }
    policy = odds_background_policy() if background else odds_live_policy()

    try:
        league_payload = await _fetch_league_odds(url, params, policy, force_refresh)
        events = league_payload["events"]
    except Exception as exc:
        if force_refresh:
            logger.error("Odds API refresh failed for %s (%s)", redact_url(url), redact_secrets(str(exc)))
            raise
        logger.error("Odds API fetch failed for %s (%s), falling back to stale cache", redact_url(url), redact_secrets(str(exc)))
        return _odds_api_cache.get_stale(cache_key)

    matched = pick_nearest_start(
        [e for e in events if _match_event(home_team, away_team, e)], start_time
    )

    if not matched:
        return None

    bookmakers = matched.get("bookmakers", [])
    if not bookmakers:
        return None

    markets = {m.get("key"): m for m in bookmakers[0].get("markets", [])}

    def find_price(market_key: str, team_name: str) -> Optional[int]:
        market = markets.get(market_key)
        if not market:
            return None
        for outcome in market.get("outcomes", []):
            if outcome.get("name") == team_name:
                return outcome.get("price")
        return None

    home_ml = find_price("h2h", home_team)
    away_ml = find_price("h2h", away_team)

    # Run line / spread and total use the book's `point` from the payload (MLB run line is
    # usually +/-1.5 but is never hard-coded; totals vary by game).
    spread = None
    spread_odds = None
    spread_away_odds = None
    spreads_market = markets.get("spreads")
    if spreads_market:
        for outcome in spreads_market.get("outcomes", []):
            if outcome.get("name") == home_team:
                spread = outcome.get("point")
                spread_odds = outcome.get("price")
            elif outcome.get("name") == away_team:
                spread_away_odds = outcome.get("price")

    total = None
    over_odds = None
    under_odds = None
    totals_market = markets.get("totals")
    if totals_market:
        for outcome in totals_market.get("outcomes", []):
            if outcome.get("name") == "Over":
                total = outcome.get("point")
                over_odds = outcome.get("price")
            if outcome.get("name") == "Under":
                under_odds = outcome.get("price")

    result = {
        "home_ml_odds": home_ml,
        "away_ml_odds": away_ml,
        "home_ml_prob": _american_to_prob(home_ml),
        "away_ml_prob": _american_to_prob(away_ml),
        "spread": spread,
        "spread_odds": spread_odds,
        "spread_away_odds": spread_away_odds,
        "total": total,
        "over_odds": over_odds,
        "under_odds": under_odds,
        "source": "the_odds_api",
        "fetched_at": league_payload["fetched_at"],
        "is_stale": False,
    }
    _odds_api_cache.store(cache_key, result)
    return result


@coalesce
async def _fetch_events(sport: str, *, background: bool = False) -> list[dict]:
    if not settings.odds_api_key:
        return []
    sport_key = SPORT_KEY_MAP.get(sport)
    if not sport_key:
        return []

    cached = _events_cache.get_fresh(sport)
    if cached is not None:
        return cached

    url = f"{settings.odds_api_base_url}/sports/{sport_key}/odds"
    params = {
        "apiKey": settings.odds_api_key,
        "regions": settings.odds_api_regions,
        "markets": "h2h",
        "oddsFormat": "american",
    }
    policy = odds_background_policy() if background else odds_live_policy()

    async def _do_fetch() -> list:
        async with upstream_client(timeout=policy.timeout, provider="odds_api") as client:
            response = await client.get(url, params=params)
            raise_for_status_redacted(response)
            return response.json()

    try:
        events = await retry_with_backoff(_do_fetch, policy, breaker=odds_circuit_breaker, source="odds_api")
        validate_odds_events(events)
    except Exception as exc:
        logger.error("Odds API events fetch failed for %s (%s), falling back to last-known list",
                      redact_url(url), redact_secrets(str(exc)))
        return _events_cache.get_stale(sport) or []

    _events_cache.store(sport, events)
    return events


@coalesce
async def _fetch_event_props(event_id: str, sport: str, *, background: bool = False) -> list[dict]:
    if not settings.odds_api_key:
        return []
    sport_key = SPORT_KEY_MAP.get(sport)
    if not sport_key:
        return []

    cache_key = f"{sport}:{event_id}"
    cached = _props_cache.get_fresh(cache_key)
    if cached is not None:
        return cached

    markets = _PLAYER_MARKETS.get(sport)
    if not markets:
        return []
    url = f"{settings.odds_api_base_url}/sports/{sport_key}/events/{event_id}/odds"
    params = {
        "apiKey": settings.odds_api_key,
        "regions": settings.odds_api_regions,
        "markets": markets,
        "oddsFormat": "american",
    }
    policy = odds_background_policy() if background else odds_live_policy()

    async def _do_fetch() -> dict:
        async with upstream_client(timeout=policy.timeout, provider="odds_api") as client:
            response = await client.get(url, params=params)
            raise_for_status_redacted(response)
            return response.json()

    try:
        data = await retry_with_backoff(_do_fetch, policy, breaker=odds_circuit_breaker, source="odds_api")
    except Exception as exc:
        logger.error("Odds API event-props fetch failed for %s (%s), falling back to last-known list",
                      redact_url(url), redact_secrets(str(exc)))
        return _props_cache.get_stale(cache_key) or []

    # Event-props market/outcome shape varies per sport/bet-type - kept on the existing
    # defensive .get() parsing below rather than a strict schema (see Task 1 note).
    props: list[dict] = []
    seen: set[tuple[str, str, float]] = set()
    for bookmaker in data.get("bookmakers", []):
        for market in bookmaker.get("markets", []):
            market_key = market.get("key")
            for outcome in market.get("outcomes", []):
                description = outcome.get("description")
                player_name = description or outcome.get("name")
                point = outcome.get("point")
                if not player_name:
                    continue
                if player_name in {"Over", "Under", "Yes", "No"} and not description:
                    continue
                if point is None:
                    continue
                key = (player_name, market_key or "", float(point))
                if key in seen:
                    continue
                seen.add(key)
                props.append({
                    "player_name": player_name,
                    "stat_type": market_key,
                    "line": float(point),
                    "price": outcome.get("price"),
                    "source": "the_odds_api",
                })
        break
    _props_cache.store(cache_key, props)
    return props


async def fetch_player_props(
    home_team: str, away_team: str, sport: str, start_time: Optional[str] = None
) -> Optional[list[dict]]:
    events = await _fetch_events(sport)
    matched = pick_nearest_start(
        [e for e in events if _match_event(home_team, away_team, e)], start_time
    )

    if not matched:
        return None

    event_id = matched.get("id")
    if not event_id:
        return None

    props = await _fetch_event_props(event_id, sport)
    return props or None


async def fetch_all_player_props(sport: str) -> list[dict]:
    events = await _fetch_events(sport)
    if not events:
        return []

    semaphore = asyncio.Semaphore(6)

    async def fetch_for_event(event: dict) -> list[dict]:
        event_id = event.get("id")
        if not event_id:
            return []
        async with semaphore:
            props = await _fetch_event_props(event_id, sport)
        for item in props:
            item["event_id"] = event_id
            item["home_team"] = event.get("home_team")
            item["away_team"] = event.get("away_team")
            item["commence_time"] = event.get("commence_time")
        return props

    tasks = [fetch_for_event(event) for event in events]
    groups = await asyncio.gather(*tasks)
    results: list[dict] = []
    for group in groups:
        results.extend(group)
    return results
