"""Team page, pregame outlook and admin import report.

GET /analytics/nfl/league                        league EPA/play table with net and ranks (public cache)
GET /analytics/nfl/teams/{espn_team_id}          team page (rows, 32-team table, roster)
GET /analytics/nfl/games/{espn_game_id}/outlook  pregame matchup card, {"outlook": null} when hidden
GET /analytics/nfl/admin/import-report           admin only: asset states and identity counts

DB-only. Aggregates only: no raw FTN rows and no job error text are ever returned (D-09).
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.analytics.nfl import team_queries
from src.api.admin.deps import ADMIN_DEPENDENCIES
from src.api.nfl_pins import pinned_keys_for
from src.api.nfl_players import SeasonType, Window, check_season, set_headers, utcnow
from src.api.nfl_schemas import (
    ImportReportResponse, NflLeagueResponse, OutlookResponse, TeamInfo, TeamPageResponse,
)
from src.core.database import get_db
from src.core.identity import get_optional_user
from src.models import NflverseAsset
from src.nflverse import identity
from src.nflverse.teams import TEAM_INFO

router = APIRouter(prefix="/analytics/nfl", tags=["nfl-analytics"])


@router.get("/teams", response_model=list[TeamInfo])
def list_teams(response: Response):
    """All 32 NFL teams (static, ESPN-verified) for team search. Declared before /teams/{id}."""
    response.headers["Cache-Control"] = "public, max-age=86400"
    return sorted(TEAM_INFO.values(), key=lambda t: t["name"])


@router.get("/league", response_model=NflLeagueResponse)
def get_league(
    response: Response,
    season: Optional[int] = Query(None, ge=2016, le=2100),
    season_type: SeasonType = "REG",
    window: Window = "season",
    db: Session = Depends(get_db),
):
    """League EPA/play table with net and ranks. No per-viewer data, so a shared cache is safe."""
    check_season(season)
    payload = team_queries.build_league(db, season, season_type, window)
    response.headers["Cache-Control"] = "public, max-age=300"
    return payload


@router.get("/teams/{espn_team_id}", response_model=TeamPageResponse)
def get_team_page(
    request: Request,
    response: Response,
    espn_team_id: str = Path(..., pattern=r"^[0-9]{1,6}$"),
    season: Optional[int] = Query(None, ge=2016, le=2100),
    season_type: SeasonType = "REG",
    window: Window = "season",
    db: Session = Depends(get_db),
):
    check_season(season)
    user = get_optional_user(db, request)
    pinned = pinned_keys_for(db, user, "nfl", "team")
    now = utcnow()
    page = team_queries.build_team_page(db, espn_team_id, season, season_type, window,
                                        pinned_keys=pinned, now=now)
    if page is None:
        raise HTTPException(status_code=404, detail="not_found")
    page["roster"] = [] if page["season"] is None else team_queries.roster_for_team(
        db, espn_team_id, page["season"], season_type, window, now=now)
    set_headers(response, db, user)
    return page


@router.get("/games/{espn_game_id}/outlook", response_model=OutlookResponse)
def get_outlook(
    request: Request,
    response: Response,
    espn_game_id: str = Path(..., pattern=r"^[A-Za-z0-9_-]{1,40}$"),
    window: Window = "season",
    db: Session = Depends(get_db),
):
    user = get_optional_user(db, request)
    pinned = pinned_keys_for(db, user, "nfl", "team")
    payload = team_queries.build_outlook(db, espn_game_id, window, utcnow(), pinned_keys=pinned)
    if payload is not None:
        payload["away"], payload["home"] = payload["away"]["team"], payload["home"]["team"]
    set_headers(response, db, user)
    return {"outlook": payload}


def _iso(value) -> Optional[str]:
    return value.isoformat() if value is not None else None


@router.get("/admin/import-report", response_model=ImportReportResponse,
            dependencies=ADMIN_DEPENDENCIES)
def get_import_report(response: Response, db: Session = Depends(get_db)):
    """Per-partition asset states and the identity (linked / quarantined / outside) counts."""
    assets = db.execute(select(NflverseAsset).order_by(NflverseAsset.dataset, NflverseAsset.partition)
                        ).scalars().all()
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Authorization, Cookie"
    return {
        "assets": [{"dataset": a.dataset, "partition": a.partition, "state": a.state,
                    "row_count": a.row_count, "generation": a.generation or 0,
                    "activated_at": _iso(a.activated_at), "upstream_seen_at": _iso(a.upstream_seen_at)}
                   for a in assets],
        "identity": identity.load_report(db),
    }
