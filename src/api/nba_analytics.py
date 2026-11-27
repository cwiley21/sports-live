"""NBA analytics API: player Advanced tab, team page, lazy shot points and pins.

GET /analytics/nba/teams                         the 30 current teams (static) for team search
GET /analytics/nba/league?season=&season_type=&window=  league teams (ratings, net, ranks) and leaders
GET /analytics/nba/players/{espn_id}/advanced    player Advanced payload
GET /analytics/nba/players/{espn_id}/shots       makes-and-misses points (2,500 attempts or fewer)
GET /analytics/nba/teams/{espn_team_id}          team page payload
GET /analytics/nba/games/{espn_game_id}/outlook  adjusted matchup, projection and market (stored fits only)
GET /analytics/nba/pins?scope=player|team        the viewer's pinned metric keys (guests: [])
PUT /analytics/nba/pins                          replace the pinned keys (401 for guests)

DB-only: no provider call, no writes except PUT /pins. Rows come from the NBA read layer, which only
ever serves "nba_stats" and "derived" values; this module has no path to the restricted-source reader,
so Sportradar data cannot reach any viewer (T-14-52).

Mounted in main.py by plan 14-14 (the Phase 14 NBA block, after the legacy routers). Tests build a small
FastAPI app that includes it.

Learner note (why a separate router): the NFL router is hard-coded to NFL metric catalogs and NFL
pins. A new prefix keeps the two sports from touching each other's code.
"""
import dataclasses
from datetime import date, datetime, timezone
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BeforeValidator
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.analytics import access
from src.api.nba_schemas import (
    NbaLeagueResponse, NbaOutlookResponse, PinsIn, PinsResponse, PlayerAdvancedResponse, PlayerShotsResponse, TeamInfo, TeamPageResponse,
)
from src.config.settings import settings
from src.core.database import get_db
from src.core.identity import get_optional_user, resolve_request_user
from src.models import Player
from src.nba_analytics import compose, pins, read_extras
from src.nba_analytics.read_player import _player_seasons, build_player_advanced
from src.nba_analytics.read_team import build_league, build_team_page
from src.nba_analytics.teams import TEAM_INFO

router = APIRouter(prefix="/analytics/nba", tags=["nba-analytics"])

Scope = Literal["player", "team"]


def utcnow() -> datetime:
    return datetime.utcnow()


def _upper(value):
    return value.strip().upper() if isinstance(value, str) else value


def _lower(value):
    return value.strip().lower() if isinstance(value, str) else value


SeasonType = Annotated[Literal["REG", "POST", "BOTH"], BeforeValidator(_upper)]
Window = Annotated[Literal["season", "l5", "l10"], BeforeValidator(_lower)]


def check_season(season: Optional[int]) -> Optional[int]:
    """The first NBA season (ESPN end-year label, default 2017) up to next year; else a 422."""
    if season is not None and not (settings.nba_first_season <= season <= date.today().year + 1):
        raise HTTPException(status_code=422, detail="season_out_of_range")
    return season


def set_headers(response: Response, db: Session, user) -> None:
    """Responses differ by viewer, so caches must key on the credentials; analysts are never shared-cached."""
    response.headers["Vary"] = "Authorization, Cookie"
    if access.viewer_roles(db, user):
        response.headers["Cache-Control"] = "private"


# ------------------------------------------------------------------ teams list

@router.get("/teams", response_model=list[TeamInfo])
def list_teams(response: Response):
    """All 30 NBA teams (static, reviewed) for team search. Declared before /teams/{id}."""
    response.headers["Cache-Control"] = "public, max-age=86400"
    return sorted((dataclasses.asdict(t) for t in TEAM_INFO.values()), key=lambda t: t["name"])


# ------------------------------------------------------------------ league

@router.get("/league", response_model=NbaLeagueResponse)
def get_league(
    response: Response,
    season: Optional[int] = Query(None),
    season_type: SeasonType = "REG",
    window: Window = "season",
    db: Session = Depends(get_db),
):
    """Public league payload: no per-viewer data, so no pins or viewer headers; cached five minutes."""
    check_season(season)
    try:
        payload = build_league(db, season, season_type, window, now=utcnow())
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid_request") from None
    response.headers["Cache-Control"] = "public, max-age=300"
    return payload


# ------------------------------------------------------------------ game outlook (15.1-15)

def _outlook_now() -> datetime:
    return datetime.now(timezone.utc)


@router.get("/games/{espn_game_id}/outlook", response_model=NbaOutlookResponse)
def get_game_outlook(response: Response, espn_game_id: str = Path(..., pattern=r"^[0-9]{1,12}$"),
                     db: Session = Depends(get_db)):
    """Public. Reads stored ratings fits and rows only (no fit in the request); an unknown game is a 200 with null blocks."""
    from src.lab.nba.outlook import build_nba_outlook
    response.headers["Cache-Control"] = "public, max-age=60"
    response.headers["Vary"] = "Authorization, Cookie"
    return build_nba_outlook(db, espn_game_id, _outlook_now())


# ------------------------------------------------------------------ pins

@router.get("/pins", response_model=PinsResponse)
def get_pins(request: Request, response: Response, sport: Literal["nba"] = Query("nba"),
             scope: Scope = Query("player"), db: Session = Depends(get_db)):
    user = get_optional_user(db, request)
    response.headers["Vary"] = "Authorization, Cookie"
    return {"metric_keys": pins.pinned_keys_for(db, user, scope)}


@router.put("/pins", response_model=PinsResponse)
def put_pins(body: PinsIn, request: Request, response: Response, db: Session = Depends(get_db)):
    user = resolve_request_user(db, request)  # 401 for guests
    response.headers["Vary"] = "Authorization, Cookie"
    try:
        keys = pins.replace_pins(db, user, body.scope, body.metric_keys)
    except pins.PinError as exc:
        status = 401 if exc.code == "unauthenticated" else 422
        raise HTTPException(status_code=status, detail=exc.code) from None
    return {"metric_keys": keys}


# ------------------------------------------------------------------ player

@router.get("/players/{espn_id}/advanced", response_model=PlayerAdvancedResponse)
def get_player_advanced(
    request: Request,
    response: Response,
    espn_id: str = Path(..., pattern=r"^[0-9]{1,12}$"),
    season: Optional[int] = Query(None),
    season_type: SeasonType = "REG",
    window: Window = "season",
    db: Session = Depends(get_db),
):
    check_season(season)
    user = get_optional_user(db, request)
    pinned = pins.pinned_keys_for(db, user, "player")
    try:
        payload = build_player_advanced(db, espn_id, season, season_type, window, pinned, now=utcnow())
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid_request") from None
    if payload is None:
        raise HTTPException(status_code=404, detail="not_found")
    compose.compose_player(db, payload, window)
    set_headers(response, db, user)
    return payload


@router.get("/players/{espn_id}/shots", response_model=PlayerShotsResponse)
def get_player_shots(
    request: Request,
    response: Response,
    espn_id: str = Path(..., pattern=r"^[0-9]{1,12}$"),
    season: Optional[int] = Query(None),
    season_type: SeasonType = "REG",
    db: Session = Depends(get_db),
):
    """Every shot as {x, y, made}; zone views are served inside /advanced, not here."""
    check_season(season)
    user = get_optional_user(db, request)
    player = db.execute(select(Player).where(Player.sport == "nba", Player.espn_id == espn_id)
                        ).scalars().first()
    if player is None:
        raise HTTPException(status_code=404, detail="not_found")
    if season is None:
        seasons = _player_seasons(db, player.id)
        season = seasons[0] if seasons else None
    points: list[dict] = []
    if season is not None:
        try:
            points = read_extras.player_shot_points(db, espn_id, season, season_type)
        except read_extras.TooManyAttempts:
            raise HTTPException(status_code=422, detail="too_many_attempts") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="invalid_request") from None
    set_headers(response, db, user)
    return {"espn_id": espn_id, "season": season, "season_type": season_type,
            "count": len(points), "points": points}


# ------------------------------------------------------------------ team

@router.get("/teams/{espn_team_id}", response_model=TeamPageResponse)
def get_team_page(
    request: Request,
    response: Response,
    espn_team_id: str = Path(..., pattern=r"^[0-9]{1,6}$"),
    season: Optional[int] = Query(None),
    season_type: SeasonType = "REG",
    window: Window = "season",
    db: Session = Depends(get_db),
):
    check_season(season)
    user = get_optional_user(db, request)
    pinned = pins.pinned_keys_for(db, user, "team")
    try:
        page = build_team_page(db, espn_team_id, season, season_type, window, pinned, now=utcnow())
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid_request") from None
    if page is None:  # unknown id or one outside the 30 current teams
        raise HTTPException(status_code=404, detail="not_found")
    compose.compose_team(db, page, window)
    set_headers(response, db, user)
    return page
