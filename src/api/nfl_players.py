"""Player Advanced endpoint: GET /analytics/nfl/players/{espn_id}/advanced.

DB-only (no provider call, no writes). Aggregates only; the response carries no raw play rows.
Identity is optional: signed-in viewers get their pinned metrics leading the tiles.
"""
from datetime import date, datetime
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BeforeValidator
from sqlalchemy.orm import Session

from src.analytics import access
from src.analytics.nfl.player_queries import build_player_advanced
from src.api.nfl_pins import pinned_keys_for
from src.api.nfl_schemas import PlayerAdvancedResponse
from src.core.database import get_db
from src.core.identity import get_optional_user
from src.nflverse import identity

router = APIRouter(prefix="/analytics/nfl", tags=["nfl-analytics"])

FIRST_SEASON = 2016


def utcnow() -> datetime:
    return datetime.utcnow()


def _upper(value):
    return value.strip().upper() if isinstance(value, str) else value


def _lower(value):
    return value.strip().lower() if isinstance(value, str) else value


SeasonType = Annotated[Literal["REG", "POST", "BOTH"], BeforeValidator(_upper)]
Window = Annotated[Literal["season", "l5", "l10"], BeforeValidator(_lower)]


def check_season(season: Optional[int]) -> Optional[int]:
    """2016 up to next year; anything else is a 422."""
    if season is not None and not (FIRST_SEASON <= season <= date.today().year + 1):
        raise HTTPException(status_code=422, detail="season_out_of_range")
    return season


def set_headers(response: Response, db: Session, user) -> None:
    response.headers["Vary"] = "Authorization, Cookie"
    if access.viewer_roles(db, user):
        response.headers["Cache-Control"] = "private"


@router.get("/players/{espn_id}/advanced", response_model=PlayerAdvancedResponse)
def get_player_advanced(
    request: Request,
    response: Response,
    espn_id: str = Path(..., pattern=r"^[0-9]{1,12}$"),
    season: Optional[int] = Query(None, ge=FIRST_SEASON, le=2100),
    season_type: SeasonType = "REG",
    window: Window = "season",
    db: Session = Depends(get_db),
):
    check_season(season)
    user = get_optional_user(db, request)
    pinned = pinned_keys_for(db, user, "nfl", "player")
    gsis = identity.gsis_for_espn_player(db, espn_id)
    payload = build_player_advanced(db, gsis or "", season, season_type, window,
                                    pinned_keys=pinned, now=utcnow())
    payload.pop("gsis_id", None)
    payload["espn_id"] = espn_id
    payload["groups"] = [{"id": g["key"], "title": g["label"], "rows": g["rows"]}
                         for g in payload["groups"]]
    set_headers(response, db, user)
    return payload
