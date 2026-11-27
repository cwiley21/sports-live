"""Strict response models for the Leagues page standings (shared by the API and bracket builder)."""
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StandingsTeam(_Strict):
    team_id: str
    abbreviation: str
    name: str
    short_name: str
    logo: Optional[str] = None
    seed: Optional[int] = None
    wins: int
    losses: int
    ties: int
    win_pct: float
    games_behind: float
    home: Optional[str] = None
    away: Optional[str] = None
    diff: Optional[int] = None
    streak: Optional[str] = None
    last_ten: Optional[str] = None
    clincher: Optional[Literal["x", "y", "e", "star"]] = None
    zone: Optional[Literal["seed", "play_in", "out"]] = None


class StandingsDivision(_Strict):
    name: str
    abbreviation: Optional[str] = None
    teams: list[StandingsTeam]


class StandingsConference(_Strict):
    name: str
    abbreviation: Optional[str] = None
    divisions: list[StandingsDivision]
    seeded: list[StandingsTeam]
    cut_line_after: int
    play_in: Optional[tuple[int, int]] = None


class StandingsResponse(_Strict):
    sport: Literal["nfl", "nba", "mlb"]
    season: int
    phase: Literal["in_season", "postseason", "offseason"]
    chip: str
    diff_label: Literal["point", "run"]
    has_last_ten: bool
    conferences: list[StandingsConference]
    updated_at: str
    is_stale: bool = False
    regular_season_available: bool = True


class BracketTeam(_Strict):
    team_id: str
    abbreviation: str
    logo: Optional[str] = None
    seed: Optional[int] = None
    score: Optional[int] = None
    winner: bool = False


class BracketMatchup(_Strict):
    id: str
    teams: list[BracketTeam]
    status: Literal["scheduled", "in_progress", "final", "series_in_progress", "series_final"]
    status_text: str
    start_time: Optional[str] = None


class BracketGroup(_Strict):
    label: Optional[str] = None
    matchups: list[BracketMatchup]


class BracketRound(_Strict):
    name: str
    order: int
    groups: list[BracketGroup]


class BracketResponse(_Strict):
    sport: Literal["nfl", "nba", "mlb"]
    season: int
    phase: Literal["in_season", "postseason", "offseason"]
    chip: str
    rounds: list[BracketRound]
    play_in: list[BracketMatchup]
    champion_team_id: Optional[str] = None
    updated_at: str
    is_stale: bool = False
