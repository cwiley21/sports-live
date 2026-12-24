"""Public Leagues page data: standings, postseason bracket and the default sport.

GET-only, unauthenticated. NFL and NBA standings come from the database first
(X-Live-Source: db); MLB and the bracket are ESPN-only. Upstream failures serve the last good copy
(`is_stale` true) or a generic 503 that carries no upstream detail.
"""
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict

from src.config.settings import settings
from src.data import standings_service as service
from src.data.standings_models import BracketResponse, StandingsResponse

router = APIRouter(prefix="/standings", tags=["standings"])

Sport = Literal["nfl", "nba", "mlb"]
UNAVAILABLE = "Standings are unavailable right now."
VARY = "Accept-Encoding"


class DefaultSportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sport: Sport


def _cache(response: Response, ttl: int) -> None:
    response.headers["Cache-Control"] = f"public, max-age={ttl}"
    response.headers["Vary"] = VARY


@router.get("/default-sport", response_model=DefaultSportResponse)
async def default_sport(response: Response) -> DefaultSportResponse:
    sport = await service.get_default_sport()
    _cache(response, service.DEFAULT_SPORT_TTL)
    return DefaultSportResponse(sport=sport)


@router.get("/{sport}", response_model=StandingsResponse)
async def standings(
    sport: Sport,
    response: Response,
    season: Optional[int] = Query(None, ge=2000, le=2100),
) -> StandingsResponse:
    try:
        result, source = await service.get_standings_with_source(sport, season)
    except service.StandingsUnavailable:
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from None
    if source == "db":
        response.headers["X-Live-Source"] = "db"
    _cache(response, settings.cache_ttl_standings)
    return result


@router.get("/{sport}/bracket", response_model=BracketResponse)
async def bracket(
    sport: Sport,
    response: Response,
    season: Optional[int] = Query(None, ge=2000, le=2100),
) -> BracketResponse:
    try:
        result = await service.get_bracket(sport, season)
    except service.StandingsUnavailable:
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from None
    _cache(response, service.bracket_ttl(result.phase))
    return result
