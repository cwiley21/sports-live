"""Per-sport parser contract. Pure data classes + Protocol; MLB plugs in here in Phase 6."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Optional, Protocol


@dataclass
class ParsedGame:
    espn_id: str
    sport: str
    season: int
    season_type: int
    week: Optional[int]
    game_date: Optional[datetime]  # naive UTC
    home_team_id: str
    home_abbr: str
    away_team_id: str
    away_abbr: str
    home_score: Optional[int]
    away_score: Optional[int]
    state: str  # pre | in | post
    status_name: str  # raw status.type.name, e.g. STATUS_FINAL
    completed: bool
    venue: Optional[str] = None


@dataclass
class ParsedPlayerLine:
    espn_player_id: str
    name: str
    first_name: Optional[str]
    last_name: Optional[str]
    jersey: Optional[str]
    headshot_url: Optional[str]
    position_abbr: Optional[str]
    team_id: str
    team_abbr: str
    starter: Optional[bool]
    did_not_play: bool
    typed: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedTeamLine:
    team_id: str
    team_abbr: str
    home_away: str
    points_for: Optional[int]
    typed: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    points_against: Optional[int] = None


@dataclass
class ParsedRosterEntry:
    espn_player_id: str
    name: str
    first_name: Optional[str]
    last_name: Optional[str]
    jersey: Optional[str]
    position_abbr: Optional[str]
    position_name: Optional[str]
    headshot_url: Optional[str]
    experience_years: Optional[int]
    roster_status: str
    injury_status: Optional[str]
    team_id: str
    team_abbr: str
    on_practice_squad: bool = False
    birth_date: Optional[date] = None


class SportParser(Protocol):
    sport: str

    def season_label(self, year: int) -> str: ...
    def season_range(self, n: int, current_year: int) -> list[int]: ...
    def include_event(self, season_type: int, week: Optional[int]) -> bool: ...
    def parse_game(self, summary: dict) -> ParsedGame: ...
    def parse_boxscore_players(self, summary: dict) -> list[ParsedPlayerLine]: ...
    def parse_team_stats(self, summary: dict) -> list[ParsedTeamLine]: ...
    def parse_roster(self, roster_json: dict, team_id: str, team_abbr: str) -> list[ParsedRosterEntry]: ...
    def parse_summary_injuries(self, summary: dict) -> list[dict]: ...
