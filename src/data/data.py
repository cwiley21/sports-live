"""Common data shapes and provider interface for sport-specific modules."""

from typing import Any, Optional, Protocol, TypedDict

# models for game summary and related data returned by sport-specific providers (NFL, NBA, etc.)
class Team(TypedDict, total=False):
    id: Optional[str]
    name: Optional[str]
    abbreviation: Optional[str]
    score: Optional[int]
    logo: Optional[str]
    record: Optional[str]
    color: Optional[str]
    alternateColor: Optional[str]
    linescores: Optional[list[int]]


class GameStatus(TypedDict, total=False):
    state: Optional[str]
    detail: Optional[str]
    description: Optional[str]
    period: int
    clock: str


class GameSummary(TypedDict, total=False):
    id: Optional[str]
    name: Optional[str]
    shortName: Optional[str]
    startTime: Optional[str]
    homeTeam: Optional[Team]
    awayTeam: Optional[Team]
    status: GameStatus
    situation: Optional[dict[str, Any]]
    currentDrive: Optional[dict[str, Any]]
    drives: list[dict[str, Any]]
    leaders: list[dict[str, Any]]
    scoringPlays: list[dict[str, Any]]
    lastUpdated: str


class SportDataProvider(Protocol):
    """Interface for sport-specific data adapters (NFL, NBA, etc.)."""

    async def get_scoreboard(self) -> dict:
        ...

    async def get_game_summary(self, game_id: str) -> GameSummary:
        ...

    async def get_plays(self, game_id: str, limit: int = 50, offset: int = 0) -> dict:
        ...

    async def get_news(self, team_filter: Optional[str] = None) -> dict:
        ...

    async def get_boxscore(self, game_id: str) -> dict:
        ...

    async def get_team_roster(self, team_id: str) -> list[dict]:
        ...

    async def get_player_gamelog(self, player_id: str, limit: int = 5) -> dict:
        ...


async def get_scoreboard() -> dict:
    raise NotImplementedError("Use a sport-specific module such as data.nfl or data.nba.")


async def get_game_summary(game_id: str) -> GameSummary:
    raise NotImplementedError("Use a sport-specific module such as data.nfl or data.nba.")


async def get_plays(game_id: str, limit: int = 50, offset: int = 0) -> dict:
    raise NotImplementedError("Use a sport-specific module such as data.nfl or data.nba.")


async def get_news(team_filter: Optional[str] = None) -> dict:
    raise NotImplementedError("Use a sport-specific module such as data.nfl or data.nba.")


async def get_boxscore(game_id: str) -> dict:
    raise NotImplementedError("Use a sport-specific module such as data.nfl or data.nba.")


async def get_team_roster(team_id: str) -> list[dict]:
    raise NotImplementedError("Use a sport-specific module such as data.nfl or data.nba.")


async def get_player_gamelog(player_id: str, limit: int = 5) -> dict:
    raise NotImplementedError("Use a sport-specific module such as data.nfl or data.nba.")
