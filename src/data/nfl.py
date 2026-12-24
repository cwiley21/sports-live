import httpx
from src.providers.espn import transport as espn_transport
from src.core.upstream import coalesce, memoize
from src.data.scoreboards import fetch_scoreboard
import asyncio
import logging
from typing import Optional
from datetime import datetime, timezone
from src.config import settings
from src.data.data import GameSummary
from src.data.espn_parse import (
    parse_team,
    parse_top_performers,
    parse_odds,
    parse_situation,
    parse_injuries,
    parse_last_five,
    parse_season_series,
    parse_team_stats,
    parse_boxscore_categories,
    parse_venue,
)
from src.data.schemas_espn import validate_scoreboard, validate_summary, ESPNDataError
from src.core.resilience import (
    retry_with_backoff,
    NoStaleCopyError,
    RetryPolicy,
    espn_circuit_breaker,
    espn_live_policy,
    espn_background_policy,
    FreshOrStaleCache,
)

logger = logging.getLogger("nfl_live.data.nfl")

SCOREBOARD = settings.espn_scoreboard_url
SUMMARY = settings.espn_summary_url
NEWS = settings.espn_news_url
TEAM_ROSTER = settings.espn_nfl_team_roster_url
TEAM_SCHEDULE = settings.espn_nfl_team_schedule_url
PLAYER_GAMELOG = settings.espn_nfl_player_gamelog_url

_scoreboard_cache = FreshOrStaleCache(ttl_seconds=settings.espn_live_status_cache_ttl_seconds)
_live_summary_cache = FreshOrStaleCache(ttl_seconds=settings.espn_live_status_cache_ttl_seconds)
_pregame_summary_cache = FreshOrStaleCache(ttl_seconds=settings.espn_pregame_status_cache_ttl_seconds)


def _to_int(value, default: int = 0) -> int:
    """Coerce ESPN values to int safely (handles lists, strings, None)."""
    if isinstance(value, list):
        return len(value)
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@coalesce
async def get_scoreboard(
    *, background: bool = False, fresh_only: bool = False, stale_only: bool = False
) -> dict:
    """Fetch all current/scheduled NFL games with scores.

    Degrades gracefully: if ESPN is unreachable or returns a malformed payload after retries,
    serves the last-known-good scoreboard flagged `is_stale: True` instead of raising. Pass
    `background=True` for non-user-blocking callers to use a more patient retry policy.
    """
    cached = _scoreboard_cache.get_fresh("scoreboard")
    if cached is not None:
        return cached
    if stale_only:
        # Gateway's last resort after the live chain failed: no network, saved copy only.
        stale = _scoreboard_cache.get_stale("scoreboard")
        if stale is None:
            raise NoStaleCopyError("scoreboard")
        return stale

    policy = espn_background_policy() if background else espn_live_policy()
    if fresh_only:
        # Single ESPN attempt: the gateway decides what to do next, not the reader.
        policy = RetryPolicy(max_retries=0, base_delay=policy.base_delay, timeout=policy.timeout)

    async def _do_fetch() -> dict:
        return await fetch_scoreboard(SCOREBOARD, policy.timeout)

    try:
        data = await retry_with_backoff(_do_fetch, policy, breaker=espn_circuit_breaker, source="espn")
        validate_scoreboard(data)  # validation gate only - `data` itself is used below unchanged
    except Exception as exc:
        if fresh_only:
            logger.error("ESPN scoreboard fetch failed (fresh_only, no stale fallback): %s", exc)
            raise
        logger.error("ESPN scoreboard fetch failed, falling back to stale cache: %s", exc)
        stale = _scoreboard_cache.get_stale("scoreboard")
        if stale is not None:
            return stale
        raise

    games = []
    for event in data.get("events", []):
        competition = event.get("competitions", [{}])[0]
        competitors = competition.get("competitors", [])

        home_team = away_team = None
        for comp in competitors:
            team_data = parse_team(comp)
            if comp.get("homeAway") == "home":
                home_team = team_data
            else:
                away_team = team_data

        status = event.get("status", {})
        status_type = status.get("type", {})

        game = {
            "id": event.get("id"),
            "name": event.get("name"),
            "shortName": event.get("shortName"),
            "homeTeam": home_team,
            "awayTeam": away_team,
            "status": {
                "state": status_type.get("state"),
                "detail": status_type.get("detail"),
                "description": status_type.get("description"),
                "period": status.get("period") or 0,
                "clock": status.get("displayClock") or "0:00",
            },
            "isLive": status_type.get("state") == "in",
            "startTime": event.get("date"),
            "odds": parse_odds((competition.get("odds") or [None])[0]),
            "topPerformers": parse_top_performers(competition),
            "situation": parse_situation(competition),
        }
        games.append(game)

    result = {
        "games": games,
        "lastUpdated": datetime.now(timezone.utc).isoformat(),
        "week": data.get("week", {}).get("number"),
        "season": data.get("season", {}).get("year"),
        "is_stale": False,
    }
    _scoreboard_cache.store("scoreboard", result)
    return result


@coalesce
async def _fetch_summary_raw(
    game_id: str,
    *,
    background: bool = False,
    require_fresh: bool = False,
    fresh_only: bool = False,
    stale_only: bool = False,
) -> dict:
    """Fetch + validate the ESPN summary payload for a game.

    Caches by live/pregame TTL once the game's status is known. `require_fresh=True` (for
    future lock/resolution-grade reads) skips any cached value and raises on failure instead of
    falling back to stale data - correctness there matters more than uptime.
    """
    if not require_fresh:
        cached = _live_summary_cache.get_fresh(game_id) or _pregame_summary_cache.get_fresh(game_id)
        if cached is not None:
            return cached
    if stale_only:
        # Gateway's last resort after the live chain failed: no network, saved copy only.
        stale = _live_summary_cache.get_stale(game_id) or _pregame_summary_cache.get_stale(game_id)
        if stale is None:
            raise NoStaleCopyError(f"summary {game_id}")
        return stale

    policy = espn_background_policy() if background else espn_live_policy()
    if fresh_only:
        # Single ESPN attempt: the gateway decides what to do next, not the reader.
        policy = RetryPolicy(max_retries=0, base_delay=policy.base_delay, timeout=policy.timeout)

    async def _do_fetch() -> dict:
        return await espn_transport.get_json(SUMMARY, params={"event": game_id}, timeout=policy.timeout)

    try:
        data = await retry_with_backoff(_do_fetch, policy, breaker=espn_circuit_breaker, source="espn")
        validate_summary(data)  # validation gate only
    except Exception as exc:
        if require_fresh:
            logger.error("Fresh-or-fail summary fetch failed for game %s: %s", game_id, exc)
            raise
        if fresh_only:
            logger.error("ESPN summary fetch failed for game %s (%s), fresh_only: no stale fallback", game_id, exc)
            raise
        logger.error("ESPN summary fetch failed for game %s (%s), falling back to stale cache", game_id, exc)
        stale = _live_summary_cache.get_stale(game_id) or _pregame_summary_cache.get_stale(game_id)
        if stale is not None:
            return stale
        raise

    data["is_stale"] = False
    status_state = (
        data.get("header", {}).get("competitions", [{}])[0].get("status", {}).get("type", {}).get("state")
    )
    # Each game lives in exactly one tier, so the stale lookups (live tier first) can never
    # return a superseded "in" snapshot once the final has been stored, or the reverse.
    if status_state == "in":
        _live_summary_cache.store(game_id, data)
        _pregame_summary_cache.discard(game_id)
    else:
        _pregame_summary_cache.store(game_id, data)
        _live_summary_cache.discard(game_id)
    return data


def _parse_leaders(data: dict) -> list[dict]:
    leaders = []
    for team_group in data.get("leaders", []):
        team_abbr = team_group.get("team", {}).get("abbreviation")
        for category in team_group.get("leaders", []):
            category_name = category.get("displayName") or category.get("name")
            for leader in category.get("leaders", []):
                athlete = leader.get("athlete", {})
                main_stat = leader.get("mainStat", {}) if isinstance(leader.get("mainStat"), dict) else {}
                stat_value = leader.get("displayValue") or leader.get("summary")
                if not stat_value and main_stat:
                    stat_value = f"{main_stat.get('value', '')} {main_stat.get('label', '')}".strip()
                leaders.append({
                    "athlete_id": athlete.get("id") or athlete.get("athleteId"),
                    "category": category_name,
                    "player": athlete.get("displayName"),
                    "team": team_abbr,
                    "stat": stat_value,
                    "headshot": athlete.get("headshot", {}).get("href") if athlete.get("headshot") else None,
                    "position": athlete.get("position", {}).get("abbreviation") if athlete.get("position") else None,
                    "jersey": athlete.get("jersey"),
                })
    return leaders


# Last-game leaders change at most once per game: cache five minutes, bounded.
@memoize(ttl_seconds=300, maxsize=256)
async def _get_previous_game_leaders(team_id: Optional[str], team_abbr: Optional[str], game_date: Optional[str]) -> list[dict]:
    if not team_id:
        return []

    schedule_url = TEAM_SCHEDULE.format(team_id=team_id)
    schedule_data = await espn_transport.get_json(schedule_url)

    events = schedule_data.get("events", [])
    if not events:
        return []

    def parse_date(value: Optional[str]) -> Optional[datetime]:
        if not value:
            return None
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None

    target_date = parse_date(game_date)
    past_events = []
    for event in events:
        competition = event.get("competitions", [{}])[0]
        status_type = competition.get("status", {}).get("type", {})
        if status_type.get("state") != "post":
            continue
        event_date = parse_date(event.get("date"))
        if target_date and event_date and event_date >= target_date:
            continue
        past_events.append((event_date, event))

    if not past_events:
        return []

    past_events.sort(key=lambda item: item[0] or datetime.min, reverse=True)
    last_event = past_events[0][1]
    last_event_id = last_event.get("id")
    if not last_event_id:
        return []

    summary_data = await _fetch_summary_raw(last_event_id)
    leaders = _parse_leaders(summary_data)
    if team_abbr:
        leaders = [leader for leader in leaders if leader.get("team") == team_abbr]
    for leader in leaders:
        leader["category"] = f"Previous Game ({team_abbr}) - {leader.get('category')}"
    return leaders


@coalesce
async def get_game_summary(
    game_id: str, *, background: bool = False, require_fresh: bool = False, fresh_only: bool = False,
    stale_only: bool = False,
) -> GameSummary:
    """Fetch detailed game info including play-by-play, drives, and stat leaders.

    `require_fresh=True` never falls back to stale cache - for future kickoff-lock/resolution use.
    """
    data = await _fetch_summary_raw(
        game_id, background=background, require_fresh=require_fresh, fresh_only=fresh_only,
        stale_only=stale_only,
    )

    # Parse game info
    game_info = data.get("header", {}).get("competitions", [{}])[0]
    competitors = game_info.get("competitors", [])

    home_team = away_team = None
    for comp in competitors:
        team_data = parse_team(comp)
        if comp.get("homeAway") == "home":
            home_team = team_data
        else:
            away_team = team_data

    # Parse status
    status = game_info.get("status", {})
    status_type = status.get("type", {})

    # Parse situation (current play state). Legacy keys kept (possessionTeam); parser keys added.
    parsed_situation = parse_situation(data)
    current_situation = None
    if parsed_situation:
        current_situation = {**parsed_situation, "possessionTeam": parsed_situation.get("possession")}

    # Parse drives
    drives_data = data.get("drives", {})
    drives = []
    for drive in drives_data.get("previous", []):
        drives.append({
            "id": drive.get("id"),
            "description": drive.get("description"),
            "result": drive.get("result"),
            "plays": _to_int(drive.get("plays")),
            "yards": _to_int(drive.get("yards")),
            "timeOfPossession": drive.get("timeOfPossession"),
            "team": drive.get("team", {}).get("abbreviation"),
        })

    # Current drive
    current_drive = drives_data.get("current", {})
    if current_drive:
        current_drive_info = {
            "description": current_drive.get("description"),
            "plays": _to_int(current_drive.get("plays")),
            "yards": _to_int(current_drive.get("yards")),
            "timeOfPossession": current_drive.get("timeOfPossession"),
            "team": current_drive.get("team", {}).get("abbreviation"),
        }
    else:
        current_drive_info = None

    # Parse stat leaders (team -> category -> leader)
    leaders = _parse_leaders(data)

    leaders_label = "Game"
    if status_type.get("state") == "pre" and leaders:
        leaders_label = "Season"
    if status_type.get("state") == "pre" and not leaders:
        leaders_label = "Last game"
        # Settlement reads (require_fresh) bypass the shared memo entirely.
        previous_leaders_fn = getattr(_get_previous_game_leaders, "uncached", _get_previous_game_leaders) if require_fresh else _get_previous_game_leaders
        team_args = [
            (home_team.get("id") if home_team else None, home_team.get("abbreviation") if home_team else None, game_info.get("date")),
            (away_team.get("id") if away_team else None, away_team.get("abbreviation") if away_team else None, game_info.get("date")),
        ]
        if stale_only:
            # Gateway stale tier runs after the live chain failed: memo only, never call ESPN.
            previous_leaders = [_get_previous_game_leaders.peek(*args) or [] for args in team_args]
        else:
            previous_leaders = await asyncio.gather(*(previous_leaders_fn(*args) for args in team_args))
        leaders = [leader for group in previous_leaders for leader in group]

    # Parse scoring plays
    scoring_plays = []
    for scoring in data.get("scoringPlays", []):
        scoring_plays.append({
            "period": scoring.get("period", {}).get("number"),
            "clock": scoring.get("clock", {}).get("displayValue"),
            "team": scoring.get("team", {}).get("abbreviation"),
            "type": scoring.get("type", {}).get("text"),
            "text": scoring.get("text"),
            "awayScore": scoring.get("awayScore"),
            "homeScore": scoring.get("homeScore"),
        })

    last_play = (current_situation or {}).get("lastPlay")
    if not last_play:
        candidates = []
        cur = drives_data.get("current")
        if isinstance(cur, dict):
            candidates.append(cur)
        candidates.extend(reversed(drives_data.get("previous", [])))
        for drv in candidates:
            plays_list = drv.get("plays") if isinstance(drv, dict) else None
            if isinstance(plays_list, list) and plays_list:
                last_play = (plays_list[-1] or {}).get("text")
                if last_play:
                    break

    return {
        "id": game_id,
        # ESPN summary headers usually omit name/shortName; derive from the teams.
        "name": data.get("header", {}).get("name")
        or (f"{away_team['name']} at {home_team['name']}" if home_team and away_team else None),
        "shortName": data.get("header", {}).get("shortName")
        or (f"{away_team['abbreviation']} @ {home_team['abbreviation']}" if home_team and away_team else None),
        "startTime": data.get("header", {}).get("competitions", [{}])[0].get("date"),
        "homeTeam": home_team,
        "awayTeam": away_team,
        "status": {
            "state": status_type.get("state"),
            "detail": status_type.get("detail"),
            "description": status_type.get("description"),
            "period": status.get("period") or 0,
            "clock": status.get("displayClock") or "0:00",
        },
        "situation": current_situation,
        "currentDrive": current_drive_info,
        "drives": drives,
        "leaders": leaders,
        "scoringPlays": scoring_plays,
        "leadersLabel": leaders_label,
        "odds": parse_odds((data.get("pickcenter") or [None])[0]),
        "lastPlay": last_play,
        "injuries": parse_injuries(data),
        "lastFive": parse_last_five(data),
        "seasonSeries": parse_season_series(data),
        "teamStats": parse_team_stats(data),
        "venue": parse_venue(data),
        "lastUpdated": datetime.now(timezone.utc).isoformat(),
        "is_stale": data.get("is_stale", False),
    }


async def get_team_roster(team_id: str) -> list[dict]:
    """Fetch full roster for a team."""
    url = TEAM_ROSTER.format(team_id=team_id)
    data = await espn_transport.get_json(url)

    players = []
    for group in data.get("athletes", []):
        for athlete in group.get("items", []):
            players.append({
                "id": athlete.get("id"),
                "name": athlete.get("displayName"),
                "position": athlete.get("position", {}).get("abbreviation"),
                "headshot": athlete.get("headshot", {}).get("href") if athlete.get("headshot") else None,
            })

    return players


async def get_plays(
    game_id: str, limit: int = 50, offset: int = 0, *, fresh_only: bool = False, stale_only: bool = False
) -> dict:
    """Fetch play-by-play for a specific game with pagination."""
    data = await _fetch_summary_raw(game_id, fresh_only=fresh_only, stale_only=stale_only)

    plays = []
    drives_data = data.get("drives", {})

    # Get plays from all drives
    all_drives = list(drives_data.get("previous", []))  # copy: cached payload must not be mutated
    current = drives_data.get("current")
    if current:
        all_drives.append(current)

    for drive in all_drives:
        drive_team = drive.get("team", {}).get("abbreviation")
        for play in drive.get("plays", []):
            plays.append({
                "id": play.get("id"),
                "text": play.get("text"),
                "clock": play.get("clock", {}).get("displayValue"),
                "period": play.get("period", {}).get("number"),
                "down": play.get("start", {}).get("down"),
                "distance": play.get("start", {}).get("distance"),
                "yardLine": play.get("start", {}).get("yardLine"),
                "yardsGained": play.get("statYardage"),
                "team": drive_team,
                "scoringPlay": play.get("scoringPlay", False),
            })

    total = len(plays)
    paginated_plays = plays[offset:offset + limit]

    return {
        "gameId": game_id,
        "plays": paginated_plays,
        "total": total,
        "limit": limit,
        "offset": offset,
        "lastUpdated": datetime.now(timezone.utc).isoformat(),
    }


async def get_news(team_filter: Optional[str] = None) -> dict:
    """Fetch NFL news, optionally filtered by team name."""
    data = await espn_transport.get_json(NEWS)

    articles = []
    for article in data.get("articles", []):
        news_item = {
            "headline": article.get("headline"),
            "description": article.get("description"),
            "published": article.get("published"),
            "link": article.get("links", {}).get("web", {}).get("href"),
            "image": article.get("images", [{}])[0].get("url") if article.get("images") else None,
        }

        # Filter by team if specified
        if team_filter:
            headline_lower = (news_item["headline"] or "").lower()
            desc_lower = (news_item["description"] or "").lower()
            if team_filter.lower() not in headline_lower and team_filter.lower() not in desc_lower:
                continue

        articles.append(news_item)

    return {
        "articles": articles,
        "lastUpdated": datetime.now(timezone.utc).isoformat(),
    }


async def get_boxscore(game_id: str, *, fresh_only: bool = False, stale_only: bool = False) -> dict:
    """Fetch box score grouped per stat category (no cross-category merging)."""
    data = await _fetch_summary_raw(game_id, fresh_only=fresh_only, stale_only=stale_only)
    return _build_boxscore(game_id, data)


def _build_boxscore(game_id: str, data: dict) -> dict:
    teams = parse_boxscore_categories(data)
    header = data.get("header", {}).get("competitions", [{}])[0]
    sides = {
        c.get("team", {}).get("abbreviation"): c.get("homeAway")
        for c in header.get("competitors", [])
    }
    empty = {"team": None, "categories": [], "teamStats": []}
    home_team = away_team = None
    for t in teams:
        if sides.get(t["team"]) == "home":
            home_team = t
        elif sides.get(t["team"]) == "away":
            away_team = t
    return {
        "gameId": game_id,
        "teams": teams,
        "homeTeam": home_team or dict(empty),
        "awayTeam": away_team or dict(empty),
        "lastUpdated": datetime.now(timezone.utc).isoformat(),
    }
