"""Small builders for hand-made games, team-game stats, weather and odds rows (Phase 15 pre-game tests).

The 4-team seed league (`_league.py`) is the shared fixture for whole-pipeline tests. These helpers are for
tests that need one specific shape: a postponed game, a stadium pair, a team alias, an odds snapshot.
Rows are added to the Session; call `db.commit()` so the builder under test (which commits and reads) sees them.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import insert

from src.models import GameOddsHistory, NflverseGame, NflverseTeamGame, WeatherForecast
from tests.lab._league import kickoff_for


def add_game(db, game_id: str, season: int, week: int, home: str, away: str, kickoff: Optional[datetime] = None, *,
             home_score: Optional[int] = None, away_score: Optional[int] = None,
             gameday: Optional[datetime] = None, stadium_id: Optional[str] = None, roof: Optional[str] = "outdoors",
             div_game: Optional[int] = 0, espn: Optional[str] = None, season_type: str = "REG",
             home_rest: Optional[int] = None, away_rest: Optional[int] = None) -> datetime:
    """Insert one nflverse_games row; returns the kickoff used (default: Sunday 17:00 UTC of the week)."""
    kickoff = kickoff if kickoff is not None else kickoff_for(season, week)
    day = gameday if gameday is not None else kickoff.astimezone(timezone.utc).replace(
        tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    db.add(NflverseGame(
        game_id=game_id, season=season, season_type=season_type, week=week, gameday=day,
        home_team=home, away_team=away, home_score=home_score, away_score=away_score, espn=espn,
        gametime="13:00", kickoff_utc=kickoff, roof=roof, stadium_id=stadium_id, div_game=div_game,
        home_rest=home_rest, away_rest=away_rest,
    ))
    return kickoff


def add_stats(db, game_id: str, team: str, opp: str, season: int, week: int, *,
              off: Optional[tuple[float, int]] = None, deff: Optional[tuple[float, int]] = None,
              season_type: str = "REG") -> None:
    """Insert nflverse_team_game rows for one team: off=(sum_epa, n_epa), deff=(sum EPA allowed, n)."""
    rows = []
    for side, pair in (("off", off), ("def", deff)):
        if pair is None:
            continue
        rows.append({"game_id": game_id, "team": team, "side": side, "season": season,
                     "season_type": season_type, "week": week, "game_date": None, "opp": opp,
                     "plays": pair[1], "sum_epa": float(pair[0]), "n_epa": int(pair[1])})
    if rows:
        db.execute(insert(NflverseTeamGame.__table__), rows)


def add_forecast(db, game_id: str, label: str, available_at: datetime, *, temp_f: Optional[float] = 50.0,
                 wind_mph: Optional[float] = 8.0, precip_prob: Optional[float] = 10.0,
                 stadium_id: Optional[str] = None) -> None:
    db.add(WeatherForecast(
        game_id=game_id, stadium_id=stadium_id, lead_label=label, fetched_at=available_at,
        available_at=available_at, forecast_for=available_at + timedelta(hours=3),
        temp_f=temp_f, wind_mph=wind_mph, precip_prob=precip_prob, source="test"))


def add_odds(db, espn_id: str, fetched_at_naive_utc: datetime, home_ml: Optional[int], away_ml: Optional[int]) -> None:
    """Insert a game_odds_history row exactly as the app stores it: `fetched_at` is NAIVE UTC."""
    assert fetched_at_naive_utc.tzinfo is None, "game_odds_history.fetched_at is stored naive"
    db.add(GameOddsHistory(
        game_id=espn_id, sport="nfl", home_ml_odds=home_ml, away_ml_odds=away_ml, source="test",
        content_hash=f"{espn_id}-{fetched_at_naive_utc.isoformat()}-{home_ml}-{away_ml}",
        fetched_at=fetched_at_naive_utc))
