"""Player and head-to-head HTTP routes backed by src.data.player_queries."""
import asyncio
import logging
from datetime import date, datetime, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.data import features
from src.data import player_news
from src.data import player_queries as pq
from src.models import Game

logger = logging.getLogger(__name__)
router = APIRouter()
BIO_FETCH_TIMEOUT = 3.0
Sport = Literal["nfl", "nba", "mlb"]


# ---- rounding (API layer only) ----
_DERIVED_3 = {"avg", "obp", "slg", "ops"}
_DERIVED_2 = {"era", "whip", "k_per_9"}


def _derived_places(k: str) -> int:
    if k in _DERIVED_3 or k.endswith("_pct"):
        return 3
    if k in _DERIVED_2:
        return 2
    return 1


def _round_block(b: Optional[dict]) -> Optional[dict]:
    if not b:
        return b
    out = dict(b)
    if isinstance(out.get("averages"), dict):
        out["averages"] = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in out["averages"].items()}
    if isinstance(out.get("derived"), dict):
        out["derived"] = {
            k: (round(v, _derived_places(k)) if isinstance(v, float) else v)
            for k, v in out["derived"].items()
        }
    return out


def _round_team_avgs(avgs: dict) -> dict:
    return {
        side: {k: (round(v, 1) if isinstance(v, float) else v) for k, v in (d or {}).items()}
        for side, d in (avgs or {}).items()
    }


# ---- response models ----
class PlayerHit(BaseModel):
    espn_id: str
    sport: str
    name: str
    position_abbr: Optional[str] = None
    current_team_abbr: Optional[str] = None
    headshot_url: Optional[str] = None


class PlayerStatusOut(BaseModel):
    injury_status: Optional[str] = None
    injury_detail: Optional[str] = None
    expected_return: Optional[str] = None
    roster_status: Optional[str] = None


class SeasonOption(BaseModel):
    season: int
    label: str


class PlayerProfile(BaseModel):
    espn_id: str
    sport: str
    name: str
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    position_abbr: Optional[str] = None
    position_name: Optional[str] = None
    jersey: Optional[str] = None
    headshot_url: Optional[str] = None
    current_team_id: Optional[str] = None
    current_team_abbr: Optional[str] = None
    experience_years: Optional[int] = None
    status: Optional[PlayerStatusOut] = None
    seasons_available: list[SeasonOption] = []
    default_season: Optional[int] = None
    season_label: Optional[str] = None
    fallback: bool = False
    incomplete_seasons: list[int] = []
    stat_strip: Optional[dict[str, Any]] = None


class SeasonRow(BaseModel):
    season: int
    season_label: Optional[str] = None
    games_played: int
    averages: dict[str, Any] = {}
    totals: dict[str, Any] = {}
    derived: dict[str, Any] = {}


class StatBlock(BaseModel):
    label: Optional[str] = None
    games: int = 0
    averages: dict[str, Any] = {}
    totals: dict[str, Any] = {}
    derived: dict[str, Any] = {}


class SplitsResponse(BaseModel):
    season: Optional[int] = None
    scope: str
    overall: Optional[StatBlock] = None
    last_5: Optional[StatBlock] = None
    last_10: Optional[StatBlock] = None
    home: Optional[StatBlock] = None
    away: Optional[StatBlock] = None
    preseason: Optional[StatBlock] = None
    regular: Optional[StatBlock] = None
    playoffs: Optional[StatBlock] = None


class OpponentOption(BaseModel):
    team_id: str
    abbr: Optional[str] = None


class VsOpponentResponse(BaseModel):
    opponent_team_id: str
    season: Optional[int] = None
    games: int = 0
    averages: dict[str, Any] = {}
    totals: dict[str, Any] = {}
    derived: dict[str, Any] = {}
    game_log: list[dict[str, Any]] = []
    available_opponents: list[OpponentOption] = []


class TeamVsTeamResponse(BaseModel):
    team_id: str
    opponent_team_id: str
    season: Optional[int] = None
    games: list[dict[str, Any]] = []
    averages: dict[str, dict[str, Any]] = {}


class OverviewResponse(BaseModel):
    espn_id: str
    sport: str
    default_season: Optional[int] = None
    season_label: Optional[str] = None
    keys: list[str] = []
    bio: dict[str, Any] = {}
    trends: dict[str, Any] = {}
    highs: dict[str, Any] = {}
    comparison: list[dict[str, Any]] = []
    injury: Optional[PlayerStatusOut] = None
    last_5: list[dict[str, Any]] = []
    splits: Optional[dict[str, Optional[StatBlock]]] = None
    available_opponents: list[OpponentOption] = []


def _require(obj, what="Player not found"):
    if obj is None:
        raise HTTPException(status_code=404, detail=what)
    return obj


# ---- routes (search declared first) ----
@router.get("/players/search", response_model=list[PlayerHit])
def search_players(
    q: str = Query("", description="name fragment (min 2 chars)"),
    sport: Optional[Sport] = None,
    limit: int = Query(10, ge=1, le=50),
    db: Session = Depends(get_db),
):
    if len(q.strip()) < 2:
        return []
    return pq.search_players(db, q, sport=sport, limit=limit)


@router.get("/players/{sport}/{espn_id}", response_model=PlayerProfile)
def player_profile(sport: Sport, espn_id: str, db: Session = Depends(get_db)):
    prof = dict(_require(pq.get_player_profile(db, sport, espn_id)))
    prof["stat_strip"] = _round_block(prof.get("stat_strip"))
    return prof


def _bio_client():
    from src.ingest.espn_client import EspnIngestClient

    return EspnIngestClient()


async def _lazy_bio(db: Session, sport: str, espn_id: str) -> None:
    """One bounded attempt to fetch a never-fetched bio; failures are swallowed."""
    from src.ingest.rosters import refresh_player_bio

    async def _go():
        player = pq._find_player(db, sport, espn_id)
        if player is None or player.bio_fetched_at is not None:
            return
        async with _bio_client() as client:
            await refresh_player_bio(db, client, player)

    try:
        await asyncio.wait_for(_go(), timeout=BIO_FETCH_TIMEOUT)
    except Exception:
        db.rollback()
        logger.info("lazy bio fetch skipped for %s %s", sport, espn_id, exc_info=True)


@router.get("/players/{sport}/{espn_id}/overview", response_model=OverviewResponse)
async def player_overview(sport: Sport, espn_id: str, db: Session = Depends(get_db)):
    await _lazy_bio(db, sport, espn_id)
    res = dict(_require(pq.get_player_overview(db, sport, espn_id)))
    for st in res["trends"]["stats"]:
        if isinstance(st.get("season_avg"), float):
            st["season_avg"] = round(st["season_avg"], 1)
    res["comparison"] = [
        {k: (round(v, 1) if isinstance(v, float) else v) for k, v in row.items()}
        for row in res["comparison"]
    ]
    if res.get("splits"):
        res["splits"] = {k: _round_block(v) for k, v in res["splits"].items()}
    return res


class PlayerNewsItem(BaseModel):
    headline: Optional[str] = None
    description: Optional[str] = None
    published: Optional[str] = None
    link: Optional[str] = None
    image: Optional[str] = None


class PlayerNewsResponse(BaseModel):
    articles: list[PlayerNewsItem]
    lastUpdated: str


@router.get("/players/{sport}/{espn_id}/news", response_model=PlayerNewsResponse)
async def player_news_route(sport: Sport, espn_id: str, db: Session = Depends(get_db)):
    _require(pq.get_player_profile(db, sport, espn_id))
    return await player_news.get_player_news(sport, espn_id)


@router.get("/players/{sport}/{espn_id}/gamelog", response_model=list[dict[str, Any]])
def player_gamelog(
    sport: Sport,
    espn_id: str,
    season: int,
    season_type: Optional[int] = Query(None, ge=1, le=3),
    db: Session = Depends(get_db),
):
    _require(pq.get_player_profile(db, sport, espn_id))
    return pq.get_game_log(db, sport, espn_id, season, season_type)


@router.get("/players/{sport}/{espn_id}/seasons", response_model=list[SeasonRow])
def player_seasons(sport: Sport, espn_id: str, db: Session = Depends(get_db)):
    _require(pq.get_player_profile(db, sport, espn_id))
    return [_round_block(r) for r in pq.get_seasons(db, sport, espn_id)]


@router.get("/players/{sport}/{espn_id}/splits", response_model=SplitsResponse)
def player_splits(sport: Sport, espn_id: str, season: Optional[int] = None, db: Session = Depends(get_db)):
    res = _require(pq.get_splits(db, sport, espn_id, season))
    return {k: (_round_block(v) if isinstance(v, dict) else v) for k, v in res.items()}


@router.get("/players/{sport}/{espn_id}/vs/{opponent_team_id}", response_model=VsOpponentResponse)
def player_vs_opponent(
    sport: Sport,
    espn_id: str,
    opponent_team_id: str,
    season: Optional[int] = None,
    db: Session = Depends(get_db),
):
    res = _require(pq.get_vs_opponent(db, sport, espn_id, opponent_team_id, season))
    return _round_block(res)


@router.get("/teams/{sport}/{team_id}/vs/{opponent_team_id}", response_model=TeamVsTeamResponse)
def team_vs_team(
    sport: Sport,
    team_id: str,
    opponent_team_id: str,
    season: Optional[int] = None,
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    res = dict(pq.get_team_vs_team(db, sport, team_id, opponent_team_id, season, limit))
    res["averages"] = _round_team_avgs(res.get("averages"))
    return res


# ---- team games (schedule + results), independent of team analytics ----
TeamGamesSport = Literal["nfl", "nba"]
UPCOMING_FALLBACK_BELOW = 3
_NOT_PLAYABLE = {"excluded", "postponed", "canceled", "cancelled", "stale", "in"}


class TeamGamesTeam(BaseModel):
    id: str
    abbr: str
    name: str
    logo: Optional[str] = None
    logo_dark: Optional[str] = None
    color: Optional[str] = None
    alternate_color: Optional[str] = None


class TeamGame(BaseModel):
    game_id: str
    start_time: str
    opponent_id: str
    opponent_label: str
    is_home: bool
    team_score: Optional[int] = None
    opponent_score: Optional[int] = None
    result: Optional[Literal["W", "L", "T"]] = None


class TeamGamesResponse(BaseModel):
    sport: str
    season: int
    current_season: int
    team: TeamGamesTeam
    upcoming: list[TeamGame] = []
    completed: list[TeamGame] = []
    upcoming_status: Literal["ok", "degraded", "unavailable"] = "ok"


def _today() -> date:
    """UTC date, consistent with _now() (the host time zone never shifts the season)."""
    return _now().date()


def _now() -> datetime:
    """Naive UTC, matching Game.game_date storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _team_catalog(sport: str, team_id: str) -> Optional[dict]:
    if sport == "nfl":
        from src.nflverse.teams import TEAM_INFO
        info = TEAM_INFO.get(team_id)
        return dict(info) if info else None
    from src.nba_analytics.teams import TEAM_INFO as NBA_INFO
    t = NBA_INFO.get(team_id)
    if t is None:
        return None
    return {"id": t.id, "abbr": t.abbr, "name": t.name, "color": t.color,
            "alternate_color": t.alternate_color, "logo": t.logo, "logo_dark": t.logo_dark}


def _label(sport: str, team_id: str, stored_abbr: Optional[str] = None) -> str:
    info = _team_catalog(sport, team_id)
    return (info or {}).get("abbr") or stored_abbr or team_id


def _utc_iso(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat() + "Z"


def _build_game(sport, team_id, gid, start, home_id, away_id, home_abbr, away_abbr, home_score, away_score,
                final: bool) -> Optional[dict]:
    if not gid or start is None or not home_id or not away_id or home_id == away_id:
        return None
    is_home = home_id == team_id
    if not is_home and away_id != team_id:
        return None
    opp_id = away_id if is_home else home_id
    out = {"game_id": str(gid), "start_time": _utc_iso(start), "opponent_id": opp_id,
           "opponent_label": _label(sport, opp_id, away_abbr if is_home else home_abbr),
           "is_home": is_home, "team_score": None, "opponent_score": None, "result": None}
    if final:
        mine, theirs = (home_score, away_score) if is_home else (away_score, home_score)
        if mine is None or theirs is None:
            return None
        out.update(team_score=mine, opponent_score=theirs,
                   result="W" if mine > theirs else "L" if mine < theirs else "T")
    return out


def _stored_team_games(db: Session, sport: str, team_id: str, season: int, now: datetime) -> dict:
    """Read and classify stored games, then release the transaction before any network wait."""
    try:
        rows = (
            db.query(Game)
            .filter(Game.sport == sport, Game.season == season,
                    or_(Game.home_team_id == team_id, Game.away_team_id == team_id))
            .all()
        )
        upcoming: list[tuple] = []
        completed: list[tuple] = []
        seen: set[str] = set()
        for g in rows:
            seen.add(str(g.espn_id))
            state = (g.state or "").lower() or None
            if g.game_date is None or state in _NOT_PLAYABLE:
                continue
            # Scoreboard stubs settle as state "post" with scores before box ingestion sets
            # `completed`; treat those as final so a just-finished game is not missing from both lists.
            is_final = g.completed is True or (
                state == "post" and g.home_score is not None and g.away_score is not None
            )
            if is_final:
                game = _build_game(sport, team_id, g.espn_id, g.game_date, g.home_team_id, g.away_team_id,
                                   g.home_team_abbr, g.away_team_abbr, g.home_score, g.away_score, True)
                if game:
                    completed.append((g.game_date, str(g.espn_id), game))
            elif not g.completed and state in (None, "pre") and g.game_date > now:
                game = _build_game(sport, team_id, g.espn_id, g.game_date, g.home_team_id, g.away_team_id,
                                   g.home_team_abbr, g.away_team_abbr, None, None, False)
                if game:
                    upcoming.append((g.game_date, str(g.espn_id), game))
        return {"upcoming": upcoming, "completed": completed, "seen": seen}
    finally:
        db.rollback()


@router.get("/teams/{sport}/{team_id}/games", response_model=TeamGamesResponse)
async def team_games(
    response: Response,
    sport: TeamGamesSport,
    team_id: str = Path(..., pattern=r"^[0-9]{1,6}$"),
    season: Optional[int] = Query(None, ge=1999, le=2100),
    db: Session = Depends(get_db),
):
    """A team's upcoming and completed games for one season (ESPN ids, team-perspective results).

    Read-only and independent of team analytics so schedules render before analytics finish.
    """
    from src.ingest.sports import get_parser

    info = _team_catalog(sport, team_id)
    if info is None:
        raise HTTPException(status_code=404, detail="not_found")
    current = get_parser(sport).current_espn_year(_today())
    effective = season if season is not None else current
    now = _now()
    stored = await asyncio.to_thread(_stored_team_games, db, sport, team_id, effective, now)
    upcoming = list(stored["upcoming"])
    status = "ok"

    if effective == current and len(upcoming) < UPCOMING_FALLBACK_BELOW:
        sched = await features.fetch_team_schedule(team_id, sport, effective)
        if sched.get("status") != "ok":
            status = "degraded" if upcoming else "unavailable"
        else:
            known = {u[1] for u in upcoming}
            for ev in sched["events"]:
                if ev["id"] in stored["seen"] or ev["id"] in known:
                    continue  # stored state (final / canceled / live) always wins
                if ev["completed"] or ev["state"] != "pre" or ev["start"] <= now:
                    continue
                game = _build_game(sport, team_id, ev["id"], ev["start"], ev["home_id"], ev["away_id"],
                                   None, None, None, None, False)
                if game:
                    known.add(ev["id"])
                    upcoming.append((ev["start"], ev["id"], game))

    upcoming.sort(key=lambda t: (t[0], t[1]))
    completed = sorted(stored["completed"], key=lambda t: (t[0], t[1]), reverse=True)
    response.headers["Cache-Control"] = "public, max-age=30"
    return {
        "sport": sport, "season": effective, "current_season": current,
        "team": {k: info.get(k) for k in ("id", "abbr", "name", "logo", "logo_dark", "color", "alternate_color")},
        "upcoming": [t[2] for t in upcoming], "completed": [t[2] for t in completed],
        "upcoming_status": status,
    }


class MatchupVs(BaseModel):
    games: int = 0
    avg: dict[str, Any] = {}


class MatchupPlayer(BaseModel):
    espn_id: str
    name: Optional[str] = None
    position: Optional[str] = None
    jersey: Optional[str] = None
    headshot_url: Optional[str] = None
    team_id: Optional[str] = None
    team_abbr: Optional[str] = None
    strip_key: str
    games: int = 0
    season_avg: dict[str, Any] = {}
    rank_key: Optional[str] = None
    rank_value: Optional[float] = None
    vs_opp: MatchupVs = MatchupVs()
    injury_status: Optional[str] = None


class MatchupTeam(BaseModel):
    team_id: str
    top_players: list[MatchupPlayer] = []


class MatchupPair(BaseModel):
    group: str
    home: Optional[MatchupPlayer] = None
    away: Optional[MatchupPlayer] = None


class GameMatchupsResponse(BaseModel):
    season: Optional[int] = None
    sport: str
    home: MatchupTeam
    away: MatchupTeam
    matchups: list[MatchupPair] = []


def _round_vals(d: dict) -> dict:
    return {k: (round(v, 1) if isinstance(v, float) else v) for k, v in (d or {}).items()}


def _round_matchup_player(p: Optional[dict]) -> Optional[dict]:
    if not p:
        return p
    out = dict(p)
    out["season_avg"] = _round_vals(p.get("season_avg"))
    if isinstance(p.get("rank_value"), float):
        out["rank_value"] = round(p["rank_value"], 1)
    out["vs_opp"] = {"games": p["vs_opp"]["games"], "avg": _round_vals(p["vs_opp"]["avg"])}
    return out


@router.get("/teams/{sport}/{home_team_id}/matchup/{away_team_id}/players",
            response_model=GameMatchupsResponse)
def game_matchup_players(
    sport: Sport,
    home_team_id: str,
    away_team_id: str,
    season: Optional[int] = None,
    per_team: int = Query(5, ge=1, le=8),
    db: Session = Depends(get_db),
):
    res = pq.get_game_matchups(db, sport, home_team_id, away_team_id, season, per_team)
    for side in ("home", "away"):
        res[side] = {**res[side], "top_players": [_round_matchup_player(p) for p in res[side]["top_players"]]}
    res["matchups"] = [
        {"group": m["group"], "home": _round_matchup_player(m["home"]), "away": _round_matchup_player(m["away"])}
        for m in res["matchups"]
    ]
    return res
