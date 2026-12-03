"""Public read-only NFL spatial endpoints (phase 22).

GET /analytics/nfl/teams/{espn_team_id}/pass-rush?side=defense|offense  dropbacks by rusher count
GET /analytics/nfl/players/{espn_id}/pass-rush                           QB dropbacks by rusher count
GET /analytics/nfl/teams/{espn_team_id}/coverage-pass-rush?side=...      coverage x rusher-bucket cells
GET /analytics/nfl/players/{espn_id}/coverage-pass-rush                  QB coverage x rusher-bucket cells

Aggregates only, no per-viewer data and no auth read, so a shared public cache is safe (T-22-14).
"""
import logging
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from sqlalchemy.orm import Session

from src.analytics.nfl import drive_queries, spatial_queries, team_queries
from src.api.nfl_players import SeasonType, check_season
from src.api.nfl_spatial_schemas import CoverageRushResponse, DriveChartResponse, PassRushResponse, RoutesResponse, RunGapsResponse, ThrowZonesResponse
from src.core.database import get_db
from src.data import nfl as nfl_data
from src.nflverse import identity

router = APIRouter(prefix="/analytics/nfl", tags=["nfl-spatial"])

logger = logging.getLogger(__name__)

CACHE = "public, max-age=300"


@router.get("/teams/{espn_team_id}/pass-rush", response_model=PassRushResponse)
def team_pass_rush(
    response: Response,
    espn_team_id: str = Path(..., pattern=r"^[0-9]{1,6}$"),
    season: Optional[int] = Query(None, ge=2016, le=2100),
    season_type: SeasonType = "REG",
    side: Literal["defense", "offense"] = "defense",
    db: Session = Depends(get_db),
):
    check_season(season)
    code = team_queries.team_code(db, espn_team_id)
    payload = spatial_queries.build_pass_rush(db, side, code, season, season_type) if code else None
    if payload is None:
        raise HTTPException(status_code=404, detail="not_found")
    response.headers["Cache-Control"] = CACHE
    return payload


@router.get("/players/{espn_id}/pass-rush", response_model=PassRushResponse)
def player_pass_rush(
    response: Response,
    espn_id: str = Path(..., pattern=r"^[0-9]{1,12}$"),
    season: Optional[int] = Query(None, ge=2016, le=2100),
    season_type: SeasonType = "REG",
    db: Session = Depends(get_db),
):
    check_season(season)
    gsis = identity.gsis_for_espn_player(db, espn_id)
    payload = spatial_queries.build_pass_rush(
        db, "qb", gsis, season, season_type, display_key=espn_id) if gsis else None
    if payload is None:
        raise HTTPException(status_code=404, detail="not_found")
    response.headers["Cache-Control"] = CACHE
    return payload


@router.get("/teams/{espn_team_id}/coverage-pass-rush", response_model=CoverageRushResponse,
            response_model_by_alias=True)
def team_coverage_pass_rush(
    response: Response,
    espn_team_id: str = Path(..., pattern=r"^[0-9]{1,6}$"),
    season: Optional[int] = Query(None, ge=2016, le=2100),
    scope: Literal["season", "total"] = "season",
    season_type: SeasonType = "REG",
    side: Literal["defense", "offense"] = "defense",
    db: Session = Depends(get_db),
):
    check_season(season)
    code = team_queries.team_code(db, espn_team_id)
    payload = (spatial_queries.build_coverage_pass_rush(db, side, code, season, scope, season_type)
               if code else None)
    if payload is None:
        raise HTTPException(status_code=404, detail="not_found")
    response.headers["Cache-Control"] = CACHE
    return payload


@router.get("/players/{espn_id}/coverage-pass-rush", response_model=CoverageRushResponse,
            response_model_by_alias=True)
def player_coverage_pass_rush(
    response: Response,
    espn_id: str = Path(..., pattern=r"^[0-9]{1,12}$"),
    season: Optional[int] = Query(None, ge=2016, le=2100),
    scope: Literal["season", "total"] = "season",
    season_type: SeasonType = "REG",
    db: Session = Depends(get_db),
):
    check_season(season)
    gsis = identity.gsis_for_espn_player(db, espn_id)
    payload = (spatial_queries.build_coverage_pass_rush(db, "qb", gsis, season, scope, season_type,
                                                        display_key=espn_id) if gsis else None)
    if payload is None:
        raise HTTPException(status_code=404, detail="not_found")
    response.headers["Cache-Control"] = CACHE
    return payload


def _team_payload(response, db, espn_team_id, season, builder, side, season_type):
    check_season(season)
    code = team_queries.team_code(db, espn_team_id)
    payload = builder(db, side, code, season, season_type) if code else None
    if payload is None:
        raise HTTPException(status_code=404, detail="not_found")
    response.headers["Cache-Control"] = CACHE
    return payload


def _player_payload(response, db, espn_id, season, build):
    check_season(season)
    gsis = identity.gsis_for_espn_player(db, espn_id)
    payload = build(gsis) if gsis else None
    if payload is None:
        raise HTTPException(status_code=404, detail="not_found")
    response.headers["Cache-Control"] = CACHE
    return payload


@router.get("/teams/{espn_team_id}/throw-zones", response_model=ThrowZonesResponse)
def team_throw_zones(
    response: Response,
    espn_team_id: str = Path(..., pattern=r"^[0-9]{1,6}$"),
    season: Optional[int] = Query(None, ge=2016, le=2100),
    season_type: SeasonType = "REG",
    side: Literal["defense", "offense"] = "offense",
    db: Session = Depends(get_db),
):
    return _team_payload(response, db, espn_team_id, season, spatial_queries.build_throw_zones,
                         side, season_type)


@router.get("/players/{espn_id}/throw-zones", response_model=ThrowZonesResponse)
def player_throw_zones(
    response: Response,
    espn_id: str = Path(..., pattern=r"^[0-9]{1,12}$"),
    season: Optional[int] = Query(None, ge=2016, le=2100),
    season_type: SeasonType = "REG",
    role: Literal["passer", "receiver"] = "passer",
    db: Session = Depends(get_db),
):
    kind = "qb" if role == "passer" else "receiver"
    return _player_payload(response, db, espn_id, season, lambda g: spatial_queries.build_throw_zones(
        db, kind, g, season, season_type, display_key=espn_id))


@router.get("/teams/{espn_team_id}/run-gaps", response_model=RunGapsResponse)
def team_run_gaps(
    response: Response,
    espn_team_id: str = Path(..., pattern=r"^[0-9]{1,6}$"),
    season: Optional[int] = Query(None, ge=2016, le=2100),
    season_type: SeasonType = "REG",
    side: Literal["defense", "offense"] = "offense",
    db: Session = Depends(get_db),
):
    return _team_payload(response, db, espn_team_id, season, spatial_queries.build_run_gaps,
                         side, season_type)


@router.get("/players/{espn_id}/run-gaps", response_model=RunGapsResponse)
def player_run_gaps(
    response: Response,
    espn_id: str = Path(..., pattern=r"^[0-9]{1,12}$"),
    season: Optional[int] = Query(None, ge=2016, le=2100),
    season_type: SeasonType = "REG",
    db: Session = Depends(get_db),
):
    return _player_payload(response, db, espn_id, season, lambda g: spatial_queries.build_run_gaps(
        db, "rusher", g, season, season_type, display_key=espn_id))


@router.get("/players/{espn_id}/routes", response_model=RoutesResponse)
def player_routes(
    response: Response,
    espn_id: str = Path(..., pattern=r"^[0-9]{1,12}$"),
    season: Optional[int] = Query(None, ge=2016, le=2100),
    season_type: SeasonType = "REG",
    db: Session = Depends(get_db),
):
    return _player_payload(response, db, espn_id, season, lambda g: spatial_queries.build_routes(
        db, g, season, season_type, display_key=espn_id))


@router.get("/games/{espn_game_id}/drives", response_model=DriveChartResponse)
async def game_drives(
    response: Response,
    espn_game_id: str = Path(..., pattern=r"^[A-Za-z0-9_-]{1,40}$"),
    db: Session = Depends(get_db),
):
    """Drive chart. Public shared cache: no identity read. ESPN failures surface as a fixed 503."""
    try:
        payload, max_age = await drive_queries.build_drive_chart(db, espn_game_id, nfl_data._fetch_summary_raw)
    except drive_queries.NotFound:
        raise HTTPException(status_code=404, detail="not_found")
    except HTTPException:
        raise
    except Exception:
        # Cause stays in the server log; the response body is a fixed string and leaks nothing.
        logger.exception("drive chart failed for espn_game_id=%s", espn_game_id)
        raise HTTPException(status_code=503, detail="upstream_unavailable")
    response.headers["Cache-Control"] = f"public, max-age={max_age}"
    return payload
