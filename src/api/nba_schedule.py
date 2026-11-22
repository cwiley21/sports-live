"""Public, read-only NBA schedule routes behind the Analytics page's date and game pickers.

GET /analytics/nba/schedule/seasons           seasons with first and last date, plus a default (season, date)
GET /analytics/nba/schedule/slate?date=       the games of one US Eastern date
GET /analytics/nba/schedule/lookup?espn_id=   season and date of one ESPN game (for deep links)

DB only: no provider call and no auth. Date semantics live in src.lab.nba.schedule; `now` is injected through
`_utc_now` so tests can pin it.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.lab.nba import EASTERN
from src.lab.nba.schedule import list_slate, lookup_game, season_overview

router = APIRouter(prefix="/analytics/nba/schedule", tags=["nba-schedule"])

CACHE_CONTROL = "public, max-age=60"
VARY = "Authorization, Cookie"
MIN_DATE = date(2016, 10, 1)
MAX_DAYS_AHEAD = 400
Status = Literal["final", "live", "scheduled", "postponed"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CurrentOut(_Strict):
    season: int
    date: str


class SeasonOut(_Strict):
    season: int
    first_date: str
    last_date: str
    n_games: int


class SeasonsResponse(_Strict):
    current: Optional[CurrentOut] = None
    seasons: list[SeasonOut]


class SlateGameOut(_Strict):
    espn_id: str
    season: int
    tip_off_utc: str
    home: Optional[str] = None
    away: Optional[str] = None
    home_id: Optional[str] = None
    away_id: Optional[str] = None
    home_score: Optional[int] = None
    away_score: Optional[int] = None
    status: Status
    model_eligible: bool


class SlateResponse(_Strict):
    date: str
    games: list[SlateGameOut]


class LookupResponse(_Strict):
    espn_id: str
    season: int
    date: Optional[str] = None
    status: Status


def _utc_now() -> datetime:
    """Indirection so tests can pin 'now'."""
    return datetime.now(timezone.utc)


def _headers(response: Response) -> None:
    response.headers["Cache-Control"] = CACHE_CONTROL
    response.headers["Vary"] = VARY


@router.get("/seasons", response_model=SeasonsResponse)
def get_seasons(response: Response, db: Session = Depends(get_db)):
    _headers(response)
    overview = season_overview(db, _utc_now())
    seasons = [{"season": s["season"], "first_date": s["first_date"].isoformat(),
                "last_date": s["last_date"].isoformat(), "n_games": s["n_games"]}
               for s in sorted(overview["seasons"], key=lambda s: s["season"], reverse=True)]
    d = overview["default"]
    return {"current": None if d is None else {"season": d["season"], "date": d["date"].isoformat()},
            "seasons": seasons}


@router.get("/slate", response_model=SlateResponse)
def get_slate(response: Response, date_: str = Query(..., alias="date"),
              db: Session = Depends(get_db)):
    _headers(response)
    try:
        day = date.fromisoformat(date_)
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid_date")
    now = _utc_now()
    today = now.astimezone(EASTERN).date()
    if day < MIN_DATE or day > today + timedelta(days=MAX_DAYS_AHEAD):
        raise HTTPException(status_code=422, detail="date_out_of_range")
    games = [{"espn_id": g.espn_id, "season": g.season, "tip_off_utc": g.tip_utc, "home": g.home_abbr,
              "away": g.away_abbr, "home_id": g.home_team_id, "away_id": g.away_team_id,
              "home_score": g.home_score, "away_score": g.away_score, "status": g.status,
              "model_eligible": g.model_eligible} for g in list_slate(db, day, now)]
    return {"date": day.isoformat(), "games": games}


@router.get("/lookup", response_model=LookupResponse)
def get_lookup(response: Response, espn_id: str = Query(..., pattern=r"^[0-9]{1,12}$"),
               db: Session = Depends(get_db)):
    _headers(response)
    info = lookup_game(db, espn_id, _utc_now())
    if info is None or info.season is None:
        raise HTTPException(status_code=404, detail="not_found")
    return {"espn_id": info.espn_id, "season": int(info.season),
            "date": None if info.eastern_date is None else info.eastern_date.isoformat(), "status": info.status}
