"""Pure provider contracts: capability constants, ProviderSpec, typed records and async ports.

No imports from src.config, src.data, src.jobs or src.analytics, so this module can be imported
anywhere without cycles.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Protocol, runtime_checkable

SCORES = "scores"
BOX_SCORE = "box_score"
INJURIES = "injuries"
ROSTER = "roster"
ANALYTICS = "analytics"
LIVE_SCOREBOARD = "live_scoreboard"
GAME_SUMMARY = "game_summary"
LIVE_PLAYS = "live_plays"
LIVE_BOXSCORE = "live_boxscore"
CAPABILITIES = frozenset({SCORES, BOX_SCORE, INJURIES, ROSTER, ANALYTICS,
                          LIVE_SCOREBOARD, GAME_SUMMARY, LIVE_PLAYS, LIVE_BOXSCORE})
SPORTS = ("nfl", "nba", "mlb")

ACCESS_CLASSES = frozenset({"public", "restricted"})
BUDGET_KINDS = frozenset({"provider_reported", "persisted_counter"})
BUDGET_PERIODS = frozenset({"month", "day"})

# fixed capability -> port method mapping
OPERATIONS = {
    SCORES: "fetch_final_scores",
    BOX_SCORE: "fetch_box_score",
    INJURIES: "fetch_injuries",
    ROSTER: "fetch_roster",
    ANALYTICS: "fetch_analytics",
    LIVE_SCOREBOARD: "fetch_live_scoreboard",
    GAME_SUMMARY: "fetch_game_summary",
    LIVE_PLAYS: "fetch_live_plays",
    LIVE_BOXSCORE: "fetch_live_boxscore",
}


class ProviderTransientError(Exception):
    """Declared transient provider failure (timeout, connect error, 5xx): dispatch falls back."""


class ProviderThrottled(ProviderTransientError):
    """The provider asked us to slow down (rate/QPS limit, not quota or auth). Retry after a pause."""


class ProviderRefused(ProviderTransientError):
    """The provider refused this server (401/403): fall back immediately and use the long breaker cooldown."""


class CapabilityUnavailable(Exception):
    """No enabled and configured provider could serve the capability."""

    def __init__(self, message: str, causes: tuple[str, ...] = ()):
        super().__init__(message)
        self.causes = causes


@dataclass(frozen=True, kw_only=True)
class ProviderSpec:
    key: str
    label: str
    capabilities: frozenset
    sports: frozenset
    enabled_setting: Optional[str] = None
    credential_settings: tuple = ()
    access_class: str = "public"
    pool: str
    breaker_name: str
    aliases: tuple = ()
    budget_kind: Optional[str] = None
    budget_cap_setting: Optional[str] = None
    budget_period: Optional[str] = None
    default_feed: bool = False
    adapter: Any = field(default=None, compare=False, repr=False)
    request_costs: Mapping = field(default_factory=dict, compare=False, repr=False)


@dataclass(frozen=True)
class FinalScore:
    provider_game_key: str
    sport: str
    home_score: int
    away_score: int
    home_label: str
    away_label: str


@dataclass(frozen=True)
class ProviderState:
    enabled: bool
    configured: bool


@dataclass(frozen=True)
class AnalyticsBatch:
    """rows carry the AnalyticsValueIn field names (including available_at and source_ref)."""

    rows: tuple
    next_cursor: dict
    done: bool


class RequestContext(Protocol):
    async def before_request(self, cost: int) -> None: ...


class NoopRequestContext:
    """Context for unbudgeted providers: every attempt is allowed, nothing is recorded."""

    async def before_request(self, cost: int = 0) -> None:
        return None


class BudgetedRequestContext:
    """Reserves budget through the supplied async (provider, cost) resolver before each attempt."""

    def __init__(self, provider: str, reserve, default_cost: int):
        self.provider = provider
        self._reserve = reserve
        self.default_cost = default_cost

    async def before_request(self, cost: Optional[int] = None) -> None:
        await self._reserve(self.provider, self.default_cost if cost is None else cost)


@runtime_checkable
class ScoresAdapter(Protocol):
    async def fetch_final_scores(self, sport: str, game_keys: Optional[list] = None, *,
                                 request_context: RequestContext) -> list: ...


@runtime_checkable
class BoxScoreAdapter(Protocol):
    async def fetch_box_score(self, sport: str, game_key: str, *, request_context: RequestContext) -> dict: ...


@runtime_checkable
class InjuriesAdapter(Protocol):
    async def fetch_injuries(self, sport: str, game_key: str, *, request_context: RequestContext) -> list: ...


@runtime_checkable
class RosterAdapter(Protocol):
    async def fetch_roster(self, sport: str, team_key: str, *, request_context: RequestContext) -> list: ...


@runtime_checkable
class AnalyticsAdapter(Protocol):
    async def fetch_analytics(self, sport: str, *, partition_key: str, cursor: dict,
                              request_context: RequestContext) -> AnalyticsBatch: ...


@runtime_checkable
class LiveScoreboardAdapter(Protocol):
    async def fetch_live_scoreboard(self, sport: str, *, request_context: RequestContext) -> dict: ...


@runtime_checkable
class GameSummaryAdapter(Protocol):
    async def fetch_game_summary(self, sport: str, game_key: str, *, request_context: RequestContext) -> dict: ...


@runtime_checkable
class LivePlaysAdapter(Protocol):
    async def fetch_live_plays(self, sport: str, game_key: str, limit: int = 50, offset: int = 0, *,
                               request_context: RequestContext) -> dict: ...


@runtime_checkable
class LiveBoxscoreAdapter(Protocol):
    async def fetch_live_boxscore(self, sport: str, game_key: str, *, request_context: RequestContext) -> dict: ...
