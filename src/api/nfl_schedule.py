"""Public, read-only NFL schedule routes behind the Analytics page's season + week selector.

GET /analytics/nfl/weeks                    seasons and weeks that have games, plus the current season/week
GET /analytics/nfl/games?season=&week=      the games of one week
GET /analytics/nfl/games/lookup?espn_id=    season and week of one ESPN game (for deep links)

Source: the nflverse schedule table (`nflverse_games`), DB only: no provider call and no auth. Only games that
carry an `espn` id can open the model predictions panel; the others are still listed with `espn_id: null`.

Kickoff: `kickoff_utc` is only filled once the nflverse schedule columns from Phase 15 are re-imported.
Until then every game falls back to its `gameday` date alone, and `kickoff_precision` says which one it is
("time" or "date") so the page never shows an invented kickoff time.

Postseason rounds are not stored separately (game_type is folded into season_type POST), so the label comes from
the order of the POST weeks in that season: Wild Card, Divisional, Conference, Super Bowl.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.models import NflverseGame
from src.nflverse.teams import normalise_abbr

router = APIRouter(prefix="/analytics/nfl", tags=["nfl-schedule"])

CACHE_CONTROL = "public, max-age=60"   # same policy as the public models route
VARY = "Authorization, Cookie"

SEASON_MIN, SEASON_MAX = 1999, 2100
WEEK_MIN, WEEK_MAX = 1, 30
POST_LABELS = ("Wild Card", "Divisional", "Conference", "Super Bowl")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WeekOut(_Strict):
    week: int
    season_type: str
    label: str
    n_games: int


class SeasonOut(_Strict):
    season: int
    weeks: list[WeekOut]


class CurrentOut(_Strict):
    season: int
    week: int


class WeeksResponse(_Strict):
    current: Optional[CurrentOut] = None
    seasons: list[SeasonOut]


class ScheduleGameOut(_Strict):
    game_id: str
    espn_id: Optional[str] = None
    home: Optional[str] = None
    away: Optional[str] = None
    kickoff_utc: Optional[str] = None
    gameday: Optional[str] = None
    kickoff_precision: Optional[Literal["time", "date"]] = None
    home_score: Optional[int] = None
    away_score: Optional[int] = None
    status: Literal["final", "scheduled"]


class WeekGamesResponse(_Strict):
    season: int
    week: int
    season_type: Optional[str] = None
    label: Optional[str] = None
    games: list[ScheduleGameOut]


class LookupResponse(_Strict):
    game_id: str
    season: int
    week: int


def _utc_now() -> datetime:
    """Indirection so tests can pin 'now'."""
    return datetime.now(timezone.utc)


def _week_label(season_type: str, week: int, post_weeks: list[int]) -> str:
    if season_type != "POST":
        return f"Week {week}"
    ordered = sorted(post_weeks)
    rank = ordered.index(week) if week in ordered else len(ordered)
    return POST_LABELS[rank] if rank < len(POST_LABELS) else f"Playoffs {rank + 1}"


def _headers(response: Response) -> None:
    response.headers["Cache-Control"] = CACHE_CONTROL
    response.headers["Vary"] = VARY


def _current(db: Session, now: datetime) -> Optional[CurrentOut]:
    """The week of the next game still to be played, counting a game day as open until the day after.

    Leaves the NFL week turning over on Wednesday (UTC), after Monday night. With no such game (off-season)
    it is the week of the latest game on the schedule.
    """
    cutoff = datetime.combine(now.date() - timedelta(days=1), time.min)
    row = db.execute(
        select(NflverseGame.season, NflverseGame.week)
        .where(NflverseGame.week.is_not(None), NflverseGame.gameday >= cutoff)
        .order_by(NflverseGame.gameday, NflverseGame.game_id).limit(1)).first()
    if row is None:
        row = db.execute(
            select(NflverseGame.season, NflverseGame.week)
            .where(NflverseGame.week.is_not(None), NflverseGame.gameday.is_not(None))
            .order_by(NflverseGame.gameday.desc(), NflverseGame.game_id.desc()).limit(1)).first()
    return None if row is None else CurrentOut(season=int(row[0]), week=int(row[1]))


@router.get("/weeks", response_model=WeeksResponse)
def get_weeks(response: Response, db: Session = Depends(get_db)):
    _headers(response)
    rows = db.execute(
        select(NflverseGame.season, NflverseGame.week, NflverseGame.season_type, func.count())
        .where(NflverseGame.week.is_not(None))
        .group_by(NflverseGame.season, NflverseGame.week, NflverseGame.season_type)
        .order_by(NflverseGame.season.desc(), NflverseGame.week)).all()
    by_season: dict[int, list[tuple[int, str, int]]] = {}
    for season, week, season_type, n in rows:
        by_season.setdefault(int(season), []).append((int(week), season_type, int(n)))
    seasons = []
    for season, items in by_season.items():
        post = [w for w, t, _ in items if t == "POST"]
        seasons.append({"season": season, "weeks": [
            {"week": w, "season_type": t, "label": _week_label(t, w, post), "n_games": n} for w, t, n in items]})
    return {"current": _current(db, _utc_now()), "seasons": seasons}


@router.get("/games", response_model=WeekGamesResponse)
def get_week_games(response: Response,
                   season: int = Query(..., ge=SEASON_MIN, le=SEASON_MAX),
                   week: int = Query(..., ge=WEEK_MIN, le=WEEK_MAX),
                   db: Session = Depends(get_db)):
    _headers(response)
    kickoff = func.coalesce(NflverseGame.kickoff_utc, NflverseGame.gameday)
    games = db.execute(select(NflverseGame).where(NflverseGame.season == season, NflverseGame.week == week)
                       .order_by(kickoff, NflverseGame.game_id)).scalars().all()
    season_type = games[0].season_type if games else None
    label = None
    if games:
        post = [int(w) for w in db.execute(
            select(NflverseGame.week).where(NflverseGame.season == season, NflverseGame.season_type == "POST",
                                            NflverseGame.week.is_not(None)).distinct()).scalars()]
        label = _week_label(season_type, week, post)
    out = []
    for g in games:
        precision = "time" if g.kickoff_utc is not None else ("date" if g.gameday is not None else None)
        final = g.home_score is not None and g.away_score is not None
        out.append({
            "game_id": g.game_id, "espn_id": g.espn,
            "home": normalise_abbr(g.home_team) if g.home_team else None,
            "away": normalise_abbr(g.away_team) if g.away_team else None,
            "kickoff_utc": None if g.kickoff_utc is None else g.kickoff_utc.isoformat(),
            "gameday": None if g.gameday is None else g.gameday.date().isoformat(),
            "kickoff_precision": precision,
            "home_score": g.home_score if final else None, "away_score": g.away_score if final else None,
            "status": "final" if final else "scheduled",
        })
    return {"season": season, "week": week, "season_type": season_type, "label": label, "games": out}


@router.get("/games/lookup", response_model=LookupResponse)
def lookup_game(response: Response,
                espn_id: str = Query(..., pattern=r"^[A-Za-z0-9_-]{1,40}$"),
                db: Session = Depends(get_db)):
    _headers(response)
    row = db.execute(select(NflverseGame.game_id, NflverseGame.season, NflverseGame.week)
                     .where(NflverseGame.espn == espn_id, NflverseGame.week.is_not(None)).limit(1)).first()
    if row is None:
        raise HTTPException(status_code=404, detail="game_not_found")
    return {"game_id": row[0], "season": int(row[1]), "week": int(row[2])}
