"""NBA slate, game lookup and season overview: the date and status semantics every NBA surface shares.

Learner notes.
* `games.game_date` is a naive UTC timestamp. A "slate date" is the US Eastern calendar date of tip-off, so a
  9:30 pm Eastern game that tips at 01:30 UTC belongs to the evening before in UTC terms. The bounds of an
  Eastern day, converted back to naive UTC, are `[midnight ET, next midnight ET)`; with zoneinfo that is
  23 hours on the spring-forward day and 25 on the fall-back day. The older `nba_analytics.season` helper
  uses a fixed UTC-5 shift; it is deliberately not reused here because it is wrong for half the year.
* A game that is not completed but tipped off more than `RESULT_LAG` ago is neither live nor final: it was
  postponed (or its result has not arrived). It is reported as "postponed" so nothing grades or publishes it.
* Everything is read-only, uses bound parameters, and returns plain frozen dataclasses or dicts so the API
  layer can serialize it without ORM objects. `now` is always injected.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from sqlalchemy import text

from src.lab.availability import RESULT_LAG
from src.lab.nba import EASTERN, REG_SEASON_TYPE, SPORT

SLATE_SEASON_TYPES = (2, 3)  # regular season and playoffs; only type 2 feeds models


@dataclass(frozen=True)
class SlateGame:
    espn_id: str
    season: int
    season_type: int
    tip_utc: str  # ISO 8601 UTC, e.g. 2026-01-16T01:30:00Z
    eastern_date: date
    home_team_id: Optional[str]
    away_team_id: Optional[str]
    home_abbr: Optional[str]
    away_abbr: Optional[str]
    status: str
    home_score: Optional[int]  # set only for final games
    away_score: Optional[int]
    model_eligible: bool


@dataclass(frozen=True)
class GameInfo:
    espn_id: str
    season: Optional[int]
    season_type: Optional[int]
    eastern_date: Optional[date]
    status: str


def _naive_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        return moment
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def eastern_day(game_date_naive_utc: datetime) -> date:
    """The US Eastern calendar date of a stored (naive UTC) instant."""
    return game_date_naive_utc.replace(tzinfo=timezone.utc).astimezone(EASTERN).date()


def slate_bounds(day: date) -> tuple[datetime, datetime]:
    """Half-open `[start, end)` of an Eastern calendar day, as naive UTC datetimes."""
    start = datetime.combine(day, time.min, tzinfo=EASTERN)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=EASTERN)
    return _naive_utc(start), _naive_utc(end)


def game_status(state: Optional[str], completed: Optional[bool], game_date: Optional[datetime],
                now: datetime) -> str:
    """final | live | postponed | scheduled (see the module notes for the postponed rule)."""
    if completed:
        return "final"
    if state == "in":
        return "live"
    if game_date is not None and _naive_utc(now) - game_date > RESULT_LAG:
        return "postponed"
    return "scheduled"


_SLATE_SQL = text(
    "SELECT espn_id, season, season_type, game_date, home_team_id, away_team_id, home_team_abbr, "
    "away_team_abbr, home_score, away_score, state, completed FROM games "
    "WHERE sport = :sport AND season_type IN (2, 3) AND game_date >= :start AND game_date < :end "
    "ORDER BY game_date, espn_id"
)
_LOOKUP_SQL = text(
    "SELECT espn_id, season, season_type, game_date, state, completed FROM games "
    "WHERE sport = :sport AND espn_id = :espn_id"
)
_SEASONS_SQL = text(
    "SELECT season, MIN(game_date), MAX(game_date), COUNT(*) FROM games "
    "WHERE sport = :sport AND season_type = :season_type AND season IS NOT NULL AND game_date IS NOT NULL "
    "GROUP BY season ORDER BY season"
)
_NEXT_SQL = text(
    "SELECT season, game_date FROM games WHERE sport = :sport AND season_type IN (2, 3) "
    "AND season IS NOT NULL AND game_date >= :start ORDER BY game_date, espn_id LIMIT 1"
)
_LAST_SQL = text(
    "SELECT season, game_date FROM games WHERE sport = :sport AND season_type IN (2, 3) "
    "AND season IS NOT NULL AND game_date IS NOT NULL ORDER BY game_date DESC, espn_id DESC LIMIT 1"
)


def list_slate(db, day: date, now: datetime) -> list[SlateGame]:
    """Regular-season and playoff games whose tip-off is on the Eastern date `day`, in tip-off order."""
    if not isinstance(day, date) or isinstance(day, datetime):
        raise TypeError("day must be a datetime.date")
    start, end = slate_bounds(day)
    rows = db.execute(_SLATE_SQL, {"sport": SPORT, "start": start, "end": end}).fetchall()
    out = []
    for r in rows:
        status = game_status(r[10], r[11], r[3], now)
        final = status == "final"
        out.append(SlateGame(
            espn_id=str(r[0]), season=int(r[1]), season_type=int(r[2]),
            tip_utc=r[3].strftime("%Y-%m-%dT%H:%M:%SZ"), eastern_date=eastern_day(r[3]),
            home_team_id=r[4], away_team_id=r[5], home_abbr=r[6], away_abbr=r[7], status=status,
            home_score=r[8] if final else None, away_score=r[9] if final else None,
            model_eligible=int(r[2]) == REG_SEASON_TYPE))
    return out


def lookup_game(db, espn_id: str, now: datetime) -> Optional[GameInfo]:
    """Identity of one NBA game by ESPN id; None for an unknown id or an id of another sport."""
    row = db.execute(_LOOKUP_SQL, {"sport": SPORT, "espn_id": str(espn_id)}).first()
    if row is None:
        return None
    tip = row[3]
    return GameInfo(espn_id=str(row[0]), season=row[1], season_type=row[2],
                    eastern_date=eastern_day(tip) if tip is not None else None,
                    status=game_status(row[4], row[5], tip, now))


def season_overview(db, now: datetime) -> dict:
    """Seasons with first_date, last_date and n_games (regular season only) plus the default (season, date).

    The default is the first date on or after today (Eastern) with a game, else the last date with a game,
    else None when the database holds no NBA games.
    """
    seasons = [{"season": int(r[0]), "first_date": eastern_day(r[1]), "last_date": eastern_day(r[2]),
                "n_games": int(r[3])}
               for r in db.execute(_SEASONS_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE}).fetchall()]
    today = _naive_utc(now).replace(tzinfo=timezone.utc).astimezone(EASTERN).date()
    row = db.execute(_NEXT_SQL, {"sport": SPORT, "start": slate_bounds(today)[0]}).first()
    if row is None:
        row = db.execute(_LAST_SQL, {"sport": SPORT}).first()
    default = None if row is None else {"season": int(row[0]), "date": eastern_day(row[1])}
    return {"seasons": seasons, "default": default}
