"""Pydantic response models for the NBA analytics API (player Advanced tab, team page, shots, pins).

Mirrors src/api/nfl_schemas.py on purpose instead of importing it, so a change to the NFL models can
never break the NBA ones. Config style matches the NFL file: plain BaseModel (unknown fields are
ignored on input; on output FastAPI's response_model drops any key that is not declared here, which
is what keeps internal builder fields out of the JSON).

The row ``source`` is a Literal of exactly "nba_stats" and "derived": a Sportradar row cannot be
serialised through these models (T-14-52). Aggregates only; no raw game rows.
"""
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Source = Literal["nba_stats", "derived"]


class WindowOption(BaseModel):
    id: str
    text: str
    accessible: str
    selected: Optional[bool] = None


class Attribution(BaseModel):
    nba_stats: bool = False
    derived_calc_version: Optional[int] = None
    source_as_of: Optional[str] = None


class TeamInfo(BaseModel):
    id: str
    abbr: str
    name: str
    color: Optional[str] = None
    alternate_color: Optional[str] = None
    logo: Optional[str] = None
    logo_dark: Optional[str] = None


class LeagueDistribution(BaseModel):
    mean: float
    sd: float
    min: float
    max: float


class MetricRow(BaseModel):
    """One metric row for a player or a team. Team rows add rank, delta, better and z."""
    key: str
    label: str
    group: str
    value: Optional[float] = None
    unit: str
    format: str
    n: Optional[int] = None
    n_unit: Optional[str] = None
    direction: str
    periods: list[str]
    source: Source
    calc_version: Optional[int] = None
    peer_avg: Optional[float] = None
    league_avg: Optional[float] = None
    peer_avg_pct: Optional[int] = None
    league_avg_pct: Optional[int] = None
    percentile: Optional[int] = None
    cohort_size: Optional[int] = None
    cohort_floor: Optional[int] = None
    cohort_unit: Optional[str] = None
    rank: Optional[int] = None
    rank_of: Optional[int] = None
    rank_order: Optional[str] = None
    delta: Optional[float] = None
    better: Optional[bool] = None
    z: Optional[float] = None
    below_floor: bool = False
    definition: str
    cohort_text: Optional[str] = None
    source_text: str
    status: str
    source_as_of: Optional[str] = None
    league_distribution: Optional[LeagueDistribution] = None


class MetricGroup(BaseModel):
    key: str
    label: str
    rows: list[MetricRow]
    source_text: Optional[str] = None


class FormPoint(BaseModel):
    date: Optional[str] = None
    opp_abbr: Optional[str] = None
    value: Optional[float] = None
    n: Optional[int] = None
    in_window: Optional[bool] = None


class FormSeries(BaseModel):
    key: str
    source: Source
    calc_version: Optional[int] = None
    points: list[FormPoint]
    league_band: Optional[dict[str, Optional[float]]] = None


class PlayerInfo(BaseModel):
    espn_id: Optional[str] = None
    name: Optional[str] = None
    position: Optional[str] = None
    position_group: Optional[str] = None
    jersey: Optional[str] = None
    headshot: Optional[str] = None
    team: Optional[TeamInfo] = None


class ShotZone(BaseModel):
    zone: str
    fgm: int
    fga: int
    pct: float
    league_pct: Optional[float] = None
    delta: Optional[float] = None


class ShotPoint(BaseModel):
    x: int
    y: int
    made: bool


class ShotsBlock(BaseModel):
    """Zone aggregates only; makes-and-misses points come from the lazy /shots endpoint."""
    zones: list[ShotZone]
    status: str
    points_available: bool = False
    season_only: bool = True
    source: str = "nba_stats"  # or "espn": which feed the shots came from


class LineupPlayer(BaseModel):
    name: str
    espn_id: Optional[str] = None


class LineupRow(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    group_id: str
    team_id: Optional[str] = None
    team_abbr: Optional[str] = None
    players: list[LineupPlayer]
    minutes: Optional[float] = None
    net: Optional[float] = None
    off: Optional[float] = None
    def_: Optional[float] = Field(None, alias="def")  # `def` is a Python keyword; the JSON key stays "def"
    team_net: Optional[float] = None


class QuadrantTeam(BaseModel):
    id: str
    abbr: str
    team: TeamInfo
    off_value: Optional[float] = None
    def_value: Optional[float] = None
    off_rank: Optional[int] = None
    def_rank: Optional[int] = None
    n: Optional[int] = None
    usable: bool = False
    source: Source
    source_as_of: Optional[str] = None


class NbaLeagueTeam(QuadrantTeam):
    games: Optional[int] = None
    early_sample: bool = False
    net: Optional[float] = None
    net_rank: Optional[int] = None


class LeaderRow(BaseModel):
    rank: int
    player_id: int
    espn_id: Optional[str] = None
    name: str
    team_abbr: Optional[str] = None
    value: float
    games: int


class LeaderCategory(BaseModel):
    key: Literal["ppg", "ts_pct", "apg", "rpg"]
    label: str
    format: str
    rank_of: int
    rows: list[LeaderRow]


class LeadersBlock(BaseModel):
    floor_minutes: int
    floor_text: str
    categories: list[LeaderCategory]


class NbaLeagueResponse(BaseModel):
    sport: Literal["nba"]
    season: Optional[int] = None
    season_label: Optional[str] = None
    season_type: str
    window: str
    windows: list[WindowOption]
    rank_of: int
    teams: list[NbaLeagueTeam]
    source: Source
    source_as_of: Optional[str] = None
    attribution: Attribution
    leaders: Optional[LeadersBlock] = None


class RosterRow(BaseModel):
    espn_id: str
    name: str
    position: Optional[str] = None
    headshot: Optional[str] = None
    headline_metric: str
    unit: str
    value: Optional[float] = None
    format: str
    peer_avg: Optional[float] = None
    n: Optional[int] = None
    n_unit: Optional[str] = None
    source: Source
    calc_version: Optional[int] = None


class RosterGroup(BaseModel):
    key: str
    label: str
    source: Source
    calc_version: Optional[int] = None
    source_text: str
    floor: Optional[int] = None
    rows: list[RosterRow]


class PlayerAdvancedResponse(BaseModel):
    espn_id: str
    player: Optional[PlayerInfo] = None
    season: Optional[int] = None
    season_label: Optional[str] = None
    seasons: list[int]
    season_type: str
    window: str
    windows: list[WindowOption]
    games_completed: int
    groups: list[MetricGroup]
    tile_keys: list[str]
    pinned_keys: list[str]
    form: Optional[FormSeries] = None
    shots: Optional[ShotsBlock] = None
    lineups: list[LineupRow]
    takeaways: dict[str, Optional[str]]
    season_only_groups: list[Literal["onoff", "lineups", "shots"]]
    has_usable_group: bool
    attribution: Attribution


class TeamPageResponse(BaseModel):
    team: TeamInfo
    season: Optional[int] = None
    season_label: Optional[str] = None
    seasons: list[int]
    season_type: str
    window: str
    windows: list[WindowOption]
    games_completed: int
    window_games: int = 0
    groups: list[MetricGroup]
    tile_keys: list[str]
    pinned_keys: list[str]
    teams: list[QuadrantTeam]
    shots: Optional[ShotsBlock] = None
    lineups: list[LineupRow]
    roster: list[RosterGroup]
    takeaways: dict[str, Optional[str]]
    season_only_groups: list[Literal["onoff", "lineups", "shots"]]
    has_usable_group: bool
    attribution: Attribution


class PlayerShotsResponse(BaseModel):
    """Lazy makes-and-misses points for one player (capped at 2,500 attempts)."""
    espn_id: str
    season: Optional[int] = None
    season_type: str
    count: int
    points: list[ShotPoint]


class PinsIn(BaseModel):
    sport: Literal["nba"] = "nba"
    scope: Literal["player", "team"]
    # No max_length here: the pins service owns the limit so the 422 detail is the code "too_many_pins".
    metric_keys: list[str] = Field(default_factory=list)


class PinsResponse(BaseModel):
    metric_keys: list[str]


# ------------------------------------------------------------------ matchup outlook (15.1-15)

class _OutlookStrict(BaseModel):
    """Fixed field set: unknown fields are rejected so fit internals can never leak (T-15.1-69)."""
    model_config = ConfigDict(extra="forbid")


class NbaOutlookTeam(_OutlookStrict):
    team_id: str
    abbr: Optional[str] = None
    off_rating_raw: Optional[float] = None
    def_rating_raw: Optional[float] = None
    net_rating_raw: Optional[float] = None
    off_rating_adj: float
    def_rating_adj: float
    net_rating_adj: float
    pace: Optional[float] = None
    games: int = 0


class NbaOutlookAdjusted(_OutlookStrict):
    n_games: Optional[int] = None
    cutoff: str
    home: NbaOutlookTeam
    away: NbaOutlookTeam


class NbaOutlookProjection(_OutlookStrict):
    possessions: float
    home_pts: float
    away_pts: float
    margin_home: float
    total: float
    margin_lo: Optional[float] = None
    margin_hi: Optional[float] = None
    total_lo: Optional[float] = None
    total_hi: Optional[float] = None


class NbaOutlookMarket(_OutlookStrict):
    total_line: Optional[float] = None
    p_home_no_vig: Optional[float] = None
    source: Optional[str] = None
    fetched_at: Optional[str] = None


class NbaOutlookResponse(_OutlookStrict):
    adjusted: Optional[NbaOutlookAdjusted] = None
    projection: Optional[NbaOutlookProjection] = None
    market: Optional[NbaOutlookMarket] = None
