"""Feature engineering: fetch recent team form and roster summaries."""

import dataclasses
import httpx
from src.providers.espn import transport as espn_transport
from src.core.upstream import coalesce
import asyncio
import logging
from cachetools import TTLCache
from datetime import datetime, timezone
from typing import Optional
from src.config import settings
from src.data.schemas_features import validate_schedule, validate_roster, FeatureDataError
from src.core.resilience import retry_with_backoff, espn_circuit_breaker, espn_live_policy, FreshOrStaleCache

logger = logging.getLogger("nfl_live.data.features")

_form_cache: TTLCache = TTLCache(maxsize=512, ttl=settings.advice_form_cache_ttl_seconds)
_roster_cache: TTLCache = TTLCache(maxsize=256, ttl=settings.advice_roster_cache_ttl_seconds)
_form_last_known: FreshOrStaleCache = FreshOrStaleCache(ttl_seconds=settings.advice_form_cache_ttl_seconds)
_roster_last_known: FreshOrStaleCache = FreshOrStaleCache(ttl_seconds=settings.advice_roster_cache_ttl_seconds)

# Sport registries: settings attribute names (resolved at call time) and labels.
_SCHEDULE_URLS = {
    "nfl": "espn_nfl_team_schedule_url",
    "nba": "espn_nba_team_schedule_url",
    "mlb": "espn_mlb_team_schedule_url",
}
_ROSTER_URLS = {
    "nfl": "espn_nfl_team_roster_url",
    "nba": "espn_nba_team_roster_url",
    "mlb": "espn_mlb_team_roster_url",
}
_LEAGUE_LABELS = {"nfl": "NFL", "nba": "NBA", "mlb": "MLB"}


@coalesce
async def fetch_team_form(
    team_id: str,
    sport: str,
    limit: int = 5,
    *,
    cache_only: bool = False,
) -> dict:
    """Return last-N form metrics for a team from DB/cache or ESPN schedule.

    When `cache_only=True`, never performs live ESPN requests; uses DB/cache only.
    """
    cache_key = f"{sport}:{team_id}:{limit}"
    cached = _form_cache.get(cache_key)
    if cached:
        return cached

    if sport == "nfl":
        # Phase 30: NFL advice form is read from our own nflverse rows, never from ESPN. This is an
        # internal payload (not a live response), so it carries no X-Live-Source header.
        result = await _nfl_form_from_db(team_id, limit)
        _form_cache[cache_key] = result
        return result

    if cache_only:
        if sport == "nba":
            result = await _nba_form_from_db(team_id, limit)
            if result.get("last5") not in ("N/A", None):
                _form_cache[cache_key] = result
                return result
        stale = _form_last_known.get_stale(cache_key)
        return stale if stale is not None else _empty_form()

    url_template = getattr(settings, _SCHEDULE_URLS.get(sport, _SCHEDULE_URLS["nfl"]))

    url = url_template.format(team_id=team_id)

    policy = espn_live_policy()

    async def _do_fetch() -> dict:
        return await espn_transport.get_json(url, timeout=policy.timeout)

    try:
        data = await retry_with_backoff(_do_fetch, policy, breaker=espn_circuit_breaker, source="espn")
        validate_schedule(data)  # validation gate only - `data` itself used below unchanged
    except Exception as exc:
        logger.error("Team-schedule fetch failed for %s:%s (%s)", sport, team_id, exc)
        stale = _form_last_known.get_stale(cache_key)
        result = stale if stale is not None else _empty_form()
        _form_cache[cache_key] = result
        return result

    events = data.get("events", [])
    completed: list[dict] = []

    for event in events:
        competition = event.get("competitions", [{}])[0]
        status = competition.get("status", {}).get("type", {})
        if status.get("state") != "post":
            continue

        competitors = competition.get("competitors", [])
        team_score: Optional[int] = None
        opp_score: Optional[int] = None
        won: Optional[bool] = None

        for comp in competitors:
            raw_score = comp.get("score") or 0
            if isinstance(raw_score, dict):
                raw_score = raw_score.get("value") or raw_score.get("displayValue") or 0
            score = int(float(raw_score))
            is_winner = comp.get("winner", False)
            is_team = comp.get("team", {}).get("id") == str(team_id)
            if is_team:
                team_score = score
                won = is_winner
            else:
                opp_score = score

        if team_score is not None and opp_score is not None and won is not None:
            completed.append({"won": won, "pts_for": team_score, "pts_against": opp_score})

    # ESPN returns chronological order; take the last N completed games
    recent = completed[-limit:] if len(completed) >= limit else completed
    recent = list(reversed(recent))  # most recent first

    if not recent:
        result = _empty_form()
        _form_cache[cache_key] = result
        return result

    wins = sum(1 for g in recent if g["won"])
    losses = len(recent) - wins
    avg_for = sum(g["pts_for"] for g in recent) / len(recent)
    avg_against = sum(g["pts_against"] for g in recent) / len(recent)

    # Compute current streak from most-recent game backward
    streak_char = "W" if recent[0]["won"] else "L"
    streak_count = 0
    for g in recent:
        if g["won"] == recent[0]["won"]:
            streak_count += 1
        else:
            break

    result = {
        "last5": f"{wins}-{losses}",
        "avg_pts_for": round(avg_for, 1),
        "avg_pts_against": round(avg_against, 1),
        "differential": round(avg_for - avg_against, 1),
        "streak": f"{streak_char}{streak_count}",
        "last_updated": datetime.now(timezone.utc).isoformat(),
        "is_stale": False,
    }

    _form_cache[cache_key] = result
    _form_last_known.store(cache_key, result)
    return result


_schedule_cache: TTLCache = TTLCache(maxsize=256, ttl=300)
# Negative cache for the optional schedule fallback, keyed like _schedule_cache.
_schedule_fail_cache: TTLCache = TTLCache(maxsize=256, ttl=60)
_SCHEDULE_SPORTS = ("nfl", "nba")
_ID_MAX = 12


def _int_or_none(value) -> Optional[int]:
    if isinstance(value, dict):
        value = value.get("value", value.get("displayValue"))
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number == number and number not in (float("inf"), float("-inf")) else None


def _parse_schedule_event(event: dict, season: int, fallback_year: Optional[int]) -> Optional[dict]:
    """Project one ESPN schedule event to a small typed dict, or None when it is unusable."""
    if not isinstance(event, dict):
        return None
    event_id = str(event.get("id") or "").strip()
    if not event_id or len(event_id) > 40 or not event_id.replace("-", "").replace("_", "").isalnum():
        return None
    season_block = event.get("season")
    year = _int_or_none(season_block.get("year")) if isinstance(season_block, dict) else None
    year = year if year is not None else fallback_year
    if year != season:  # no evidence of the requested season, or a different one
        return None
    try:
        raw_date = str(event.get("date") or "")
        start = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
    except ValueError:
        return None
    if start.tzinfo is None:
        return None
    start = start.astimezone(timezone.utc).replace(tzinfo=None)
    competitions = event.get("competitions")
    comp = competitions[0] if isinstance(competitions, list) and competitions and isinstance(competitions[0], dict) else None
    if comp is None:
        return None
    status_type = ((comp.get("status") or {}).get("type") or {}) if isinstance(comp.get("status"), dict) else {}
    sides: dict[str, dict] = {}
    for competitor in comp.get("competitors") or []:
        if not isinstance(competitor, dict):
            return None
        side = competitor.get("homeAway")
        team = competitor.get("team")
        team_id = str(team.get("id") or "") if isinstance(team, dict) else ""
        if side not in ("home", "away") or side in sides or not team_id.isdigit() or len(team_id) > _ID_MAX:
            return None
        sides[side] = {"id": team_id, "score": _int_or_none(competitor.get("score"))}
    if set(sides) != {"home", "away"} or sides["home"]["id"] == sides["away"]["id"]:
        return None
    return {
        "id": event_id,
        "start": start,
        "state": status_type.get("state"),
        "status_name": status_type.get("name"),
        "completed": status_type.get("completed") is True,
        "home_id": sides["home"]["id"], "away_id": sides["away"]["id"],
        "home_score": sides["home"]["score"], "away_score": sides["away"]["score"],
    }


@coalesce
async def fetch_team_schedule(team_id: str, sport: str, season: int) -> dict:
    """Return a team's ESPN schedule projected to typed events for one explicit season.

    Result: {"status": "ok" | "unavailable", "events": [...]}. "ok" means the payload was
    validated AND the provider confirmed the requested season (an empty "ok" is a real empty
    schedule). Any transport, schema or season-evidence failure gives "unavailable" with no
    events; raw provider errors never leave this function. Successful reads are cached 5 minutes;
    failures are cached for a short window so an outage does not repeat the upstream call on
    every page view. This fallback is optional for display, so it makes a single attempt.
    """
    if sport not in _SCHEDULE_SPORTS:
        return {"status": "unavailable", "events": []}
    cache_key = f"{sport}:{team_id}:{season}"
    cached = _schedule_cache.get(cache_key)
    if cached is not None:
        return cached
    if _schedule_fail_cache.get(cache_key) is not None:
        return {"status": "unavailable", "events": []}
    result = await _fetch_team_schedule_uncached(team_id, sport, season)
    if result["status"] == "ok":
        _schedule_cache[cache_key] = result
    else:
        _schedule_fail_cache[cache_key] = True
    return result


async def _fetch_team_schedule_uncached(team_id: str, sport: str, season: int) -> dict:
    url = getattr(settings, _SCHEDULE_URLS[sport]).format(team_id=team_id)
    # One attempt: the caller already has stored rows or a degraded state to show.
    policy = dataclasses.replace(espn_live_policy(), max_retries=0)

    async def _do_fetch() -> dict:
        return await espn_transport.get_json(url, params={"season": season}, timeout=policy.timeout)

    try:
        data = await retry_with_backoff(_do_fetch, policy, breaker=espn_circuit_breaker, source="espn")
        validate_schedule(data)
    except Exception as exc:
        logger.error("Team-schedule fetch failed for %s:%s (%s)", sport, team_id, type(exc).__name__)
        return {"status": "unavailable", "events": []}

    top = data.get("season") if isinstance(data, dict) else None
    response_year = _int_or_none(top.get("year")) if isinstance(top, dict) else None
    if response_year is not None and response_year != season:
        return {"status": "unavailable", "events": []}
    raw_events = data.get("events") or []
    events = [e for e in (_parse_schedule_event(ev, season, response_year) for ev in raw_events) if e is not None]
    if not events and response_year is None:
        # Empty (or all-unconfirmed) payload with no season evidence: cannot call it an empty season.
        return {"status": "unavailable", "events": []}
    return {"status": "ok", "events": events}

async def _nfl_form_from_db(team_id: str, limit: int) -> dict:
    """DB form for an NFL ESPN team id; the empty form on any failure (class name logged only)."""
    try:
        from src.core.database import SessionLocal
        from src.data.db_substitutes import nfl_team_form
        from src.nflverse.teams import TEAM_INFO

        abbr = TEAM_INFO[str(team_id)]["abbr"]

        def _read() -> dict:
            db = SessionLocal()
            try:
                return nfl_team_form(db, abbr, limit)
            finally:
                db.close()

        return await asyncio.to_thread(_read)
    except Exception as exc:
        logger.warning("NFL DB team form failed for %s (%s)", team_id, type(exc).__name__)
        return _empty_form()


async def _nba_form_from_db(team_id: str, limit: int) -> dict:
    """DB form for an NBA ESPN team id from stored completed Game rows; empty form on failure."""
    try:
        from sqlalchemy import or_, select
        from src.core.database import SessionLocal
        from src.models import Game

        tid = str(team_id)

        def _read() -> dict:
            db = SessionLocal()
            try:
                rows = db.execute(
                    select(Game)
                    .where(
                        Game.sport == "nba",
                        Game.completed.is_(True),
                        Game.home_score.is_not(None),
                        Game.away_score.is_not(None),
                        or_(Game.home_team_id == tid, Game.away_team_id == tid),
                    )
                    .order_by(Game.game_date.desc())
                    .limit(limit)
                ).scalars().all()
                if not rows:
                    return _empty_form()
                games = []
                for g in rows:
                    is_home = str(g.home_team_id) == tid
                    pf = int(g.home_score if is_home else g.away_score)
                    pa = int(g.away_score if is_home else g.home_score)
                    games.append({"won": pf > pa, "pts_for": pf, "pts_against": pa})
                wins = sum(1 for g in games if g["won"])
                losses = len(games) - wins
                avg_for = sum(g["pts_for"] for g in games) / len(games)
                avg_against = sum(g["pts_against"] for g in games) / len(games)
                streak_char = "W" if games[0]["won"] else "L"
                streak_count = 0
                for g in games:
                    if g["won"] == games[0]["won"]:
                        streak_count += 1
                    else:
                        break
                return {
                    "last5": f"{wins}-{losses}",
                    "avg_pts_for": round(avg_for, 1),
                    "avg_pts_against": round(avg_against, 1),
                    "differential": round(avg_for - avg_against, 1),
                    "streak": f"{streak_char}{streak_count}",
                    "last_updated": datetime.now(timezone.utc).isoformat(),
                    "is_stale": False,
                }
            finally:
                db.close()

        return await asyncio.to_thread(_read)
    except Exception as exc:
        logger.warning("NBA DB team form failed for %s (%s)", team_id, type(exc).__name__)
        return _empty_form()


def _empty_form() -> dict:
    return {
        "last5": "N/A",
        "avg_pts_for": None,
        "avg_pts_against": None,
        "differential": None,
        "streak": "N/A",
        "last_updated": None,
    }


@coalesce
async def fetch_team_roster_summary(
    team_id: str,
    sport: str,
    limit: int = 8,
    *,
    cache_only: bool = False,
) -> dict:
    """Fetch a lightweight roster summary for advice context."""
    cache_key = f"{sport}:{team_id}:{limit}"
    cached = _roster_cache.get(cache_key)
    if cached:
        return cached

    if sport == "nfl":
        # Phase 30: no ESPN roster call for NFL advice; the empty summary is the degraded shape
        # the advice prompt already tolerates.
        return _empty_roster(team_id)

    if cache_only:
        stale = _roster_last_known.get_stale(cache_key)
        return stale if stale is not None else _empty_roster(team_id)

    url_template = getattr(settings, _ROSTER_URLS.get(sport, _ROSTER_URLS["nfl"]))

    url = url_template.format(team_id=team_id)

    policy = espn_live_policy()

    async def _do_fetch() -> dict:
        return await espn_transport.get_json(url, timeout=policy.timeout)

    try:
        data = await retry_with_backoff(_do_fetch, policy, breaker=espn_circuit_breaker, source="espn")
        validate_roster(data)  # validation gate only
    except Exception as exc:
        logger.error("Roster fetch failed for %s:%s (%s)", sport, team_id, exc)
        stale = _roster_last_known.get_stale(cache_key)
        result = stale if stale is not None else _empty_roster(team_id)
        _roster_cache[cache_key] = result
        return result

    players: list[dict] = []
    for group in data.get("athletes", []):
        for athlete in group.get("items", []):
            players.append({
                "player_id": athlete.get("id"),
                "name": athlete.get("displayName"),
                "position": athlete.get("position", {}).get("abbreviation"),
            })

    result = {
        "team_id": team_id,
        "team_abbr": None,
        "status": "unknown",
        "key_players": players[:limit],
        "last_updated": datetime.now(timezone.utc).isoformat(),
        "is_stale": False,
    }

    _roster_cache[cache_key] = result
    _roster_last_known.store(cache_key, result)
    return result


def _empty_roster(team_id: str) -> dict:
    return {
        "team_id": team_id,
        "team_abbr": None,
        "status": "unknown",
        "key_players": [],
        "last_updated": None,
    }


def build_matchup_payload(
    game: dict,
    odds: Optional[object],
    home_form: dict,
    away_form: dict,
    availability: Optional[dict],
    data_status: Optional[dict],
    prediction_type: str,
    pick: str,
    wager_amount: float,
    sport: str = "nfl",
) -> dict:
    """Assemble the compact JSON payload sent to the LLM."""
    home = game.get("homeTeam") or {}
    away = game.get("awayTeam") or {}

    home_abbr = home.get("abbreviation", "HOME")
    away_abbr = away.get("abbreviation", "AWAY")

    # Determine the odds for this specific pick
    pick_odds_value: Optional[int] = None
    if odds:
        if prediction_type == "moneyline":
            pick_odds_value = (
                odds.home_ml_odds if pick.upper() == home_abbr.upper() else odds.away_ml_odds
            )
        elif prediction_type == "spread":
            away_spread_price = getattr(odds, "spread_away_odds", None)
            if pick.upper() == away_abbr.upper() and away_spread_price is not None:
                pick_odds_value = away_spread_price
            else:
                pick_odds_value = odds.spread_odds
        elif prediction_type == "over_under":
            pick_odds_value = odds.over_odds if pick.upper() == "OVER" else odds.under_odds

    def fmt_odds(v: Optional[int]) -> Optional[str]:
        if v is None:
            return None
        return f"+{v}" if v > 0 else str(v)

    to_win: Optional[float] = None
    if pick_odds_value is not None and wager_amount > 0:
        if pick_odds_value > 0:
            to_win = round(wager_amount * (pick_odds_value / 100), 2)
        else:
            to_win = round(wager_amount * (100 / abs(pick_odds_value)), 2)

    odds_block: dict = {}
    if odds:
        odds_block = {
            "home_ml": fmt_odds(odds.home_ml_odds),
            "away_ml": fmt_odds(odds.away_ml_odds),
            "spread": odds.spread,
            "spread_odds": fmt_odds(odds.spread_odds),
            "spread_away_odds": fmt_odds(getattr(odds, "spread_away_odds", None)),
            "total": odds.total,
            "over_odds": fmt_odds(odds.over_odds),
            "under_odds": fmt_odds(odds.under_odds),
        }

    payload = {
        "matchup": {
            "game_id": game.get("id"),
            "league": _LEAGUE_LABELS.get(sport, "NFL"),
            "home": home_abbr,
            "away": away_abbr,
            "home_name": home.get("name"),
            "away_name": away.get("name"),
            "home_record": home.get("record"),
            "away_record": away.get("record"),
            "start_time": game.get("startTime"),
            "status": (game.get("status") or {}).get("state"),
        },
        "odds": odds_block or None,
        "form": {
            "home": home_form,
            "away": away_form,
        },
        "availability": availability or {},
        "data_status": data_status or {},
        "user_pick": {
            "type": prediction_type,
            "pick": pick,
            "odds": fmt_odds(pick_odds_value),
            "wager": wager_amount,
            "to_win": to_win,
        },
    }

    return payload
