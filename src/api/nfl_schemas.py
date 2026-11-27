"""Pydantic response models for the NFL analytics API (player, team and outlook).

Shared by src/api/nfl_players.py and src/api/nfl_teams.py. Aggregates only: no raw play rows,
and no FTN row fields (D-09).
"""
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class WindowOption(BaseModel):
    id: str
    text: str
    accessible: str
    selected: Optional[bool] = None


class Attribution(BaseModel):
    nflverse: bool = True
    ngs: bool = False
    ftn: bool = False
    source_as_of: Optional[str] = None


class MetricRow(BaseModel):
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
    peer_avg: Optional[float] = None
    league_avg: Optional[float] = None
    percentile: Optional[int] = None
    cohort_size: Optional[int] = None
    cohort_floor: Optional[int] = None
    cohort_unit: Optional[str] = None
    rank: Optional[int] = None
    rank_of: Optional[int] = None
    definition: str
    cohort_text: Optional[str] = None
    source_text: str
    coverage_text: Optional[str] = None
    status: str
    below_floor: bool = False
    peer_avg_pct: Optional[int] = None
    league_avg_pct: Optional[int] = None
    source_as_of: Optional[str] = None


class MetricGroup(BaseModel):
    id: str
    title: str
    rows: list[MetricRow]


class FormPoint(BaseModel):
    date: Optional[str] = None
    opp_abbr: Optional[str] = None
    value: Optional[float] = None
    n: Optional[int] = None
    in_window: Optional[bool] = None


class PlayerInfo(BaseModel):
    name: Optional[str] = None
    position: Optional[str] = None
    position_group: Optional[str] = None
    team: Optional[str] = None


class FormSeries(BaseModel):
    key: str
    points: list[FormPoint]
    league_band: Optional[dict[str, Optional[float]]] = None


class PlayerAdvancedResponse(BaseModel):
    volume_takeaway: Optional[str] = None
    espn_id: str
    player: Optional[PlayerInfo] = None
    seasons: list[int]
    season: Optional[int] = None
    season_type: str
    window: str
    windows: list[WindowOption]
    games_completed: int
    groups: list[MetricGroup]
    tile_keys: list[str]
    pinned_keys: list[str]
    form: Optional[FormSeries] = None
    takeaways: dict[str, Optional[str]]
    season_only_note: bool
    has_usable_group: bool
    attribution: Attribution


# ------------------------------------------------------------------ team page and outlook (plan 15)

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


class TeamRow(BaseModel):
    key: str
    label: str
    group: str
    side: str
    value: Optional[float] = None
    unit: str
    format: str
    n: Optional[int] = None
    n_unit: Optional[str] = None
    direction: str
    periods: list[str]
    league_avg: Optional[float] = None
    delta: Optional[float] = None
    better: Optional[bool] = None
    z: Optional[float] = None
    rank: Optional[int] = None
    rank_of: Optional[int] = None
    cohort_size: Optional[int] = None
    cohort_unit: Optional[str] = None
    league_distribution: Optional[LeagueDistribution] = None
    definition: str
    cohort_text: Optional[str] = None
    source_text: str
    coverage_text: Optional[str] = None
    status: str
    source_as_of: Optional[str] = None


class TendencyRow(TeamRow):
    source: str
    rank_order: str


class TendencyCoverage(BaseModel):
    first_season: int
    last_season: int
    keys: list[str]


class TendencyTakeaways(BaseModel):
    t7: Optional[str] = None
    t8: dict[str, dict[str, Optional[str]]] = Field(default_factory=dict)


class TendencyBlock(BaseModel):
    rows: list[TendencyRow]
    stands_out: list[str]
    coverage: Optional[TendencyCoverage] = None
    season_only_note: bool
    takeaways: TendencyTakeaways


class TeamRows(BaseModel):
    offense: list[TeamRow]
    defense: list[TeamRow]
    charting: list[TeamRow]


class TeamTableEntry(BaseModel):
    id: str
    abbr: str
    team: TeamInfo
    off_value: Optional[float] = None
    def_value: Optional[float] = None
    off_rank: Optional[int] = None
    def_rank: Optional[int] = None
    n: Optional[int] = None
    source_as_of: Optional[str] = None


class NflLeagueTeam(TeamTableEntry):
    games: Optional[int] = None
    early_sample: bool = False
    net: Optional[float] = None
    net_rank: Optional[int] = None


class NflLeagueResponse(BaseModel):
    sport: Literal["nfl"]
    season: Optional[int] = None
    season_type: str
    window: str
    windows: list[WindowOption]
    rank_of: int
    teams: list[NflLeagueTeam]
    source_as_of: Optional[str] = None
    attribution: Attribution


class RosterRow(BaseModel):
    espn_id: str
    name: str
    position: Optional[str] = None
    headshot: Optional[str] = None
    headline_metric: str
    value: Optional[float] = None
    peer_avg: Optional[float] = None
    n: Optional[int] = None
    unit: str
    format: str
    n_unit: Optional[str] = None


class RosterGroup(BaseModel):
    key: str
    label: str
    rows: list[RosterRow]


class TeamPageResponse(BaseModel):
    tendencies: Optional[TendencyBlock] = None
    team: TeamInfo
    season: Optional[int] = None
    seasons: list[int]
    season_type: str
    window: str
    windows: list[WindowOption]
    games_completed: int
    tile_keys: list[str]
    pinned_keys: list[str]
    rows: TeamRows
    teams: list[TeamTableEntry]
    roster: list[RosterGroup]
    takeaways: dict[str, Optional[str]]
    season_only_note: bool
    has_usable_data: bool
    attribution: Attribution


class Verdict(BaseModel):
    text: str
    verdict: str
    side: Optional[str] = None
    gap: Optional[float] = None


class OutlookTile(BaseModel):
    key: str
    side: str
    team_side: str
    abbr: str
    team: TeamInfo
    label: str
    value: Optional[float] = None
    unit: str
    format: str
    delta: Optional[float] = None
    better: Optional[bool] = None
    rank: Optional[int] = None
    rank_of: Optional[int] = None
    n: Optional[int] = None
    n_unit: Optional[str] = None
    source_as_of: Optional[str] = None


class TapeRow(BaseModel):
    key: str
    defense_key: str
    label: str
    format: str
    unit: str
    away_value: Optional[float] = None
    home_value: Optional[float] = None
    away_z: Optional[float] = None
    home_z: Optional[float] = None
    offense_value: Optional[float] = None
    defense_value: Optional[float] = None
    offense_z: Optional[float] = None
    defense_z: Optional[float] = None


class TapeGroup(BaseModel):
    key: str
    label: str
    offense_abbr: str
    defense_abbr: str
    offense_side: str
    rows: list[TapeRow]
    verdict: Verdict


class UnitMatchup(BaseModel):
    """One unit-versus-unit pairing (R-06): adjusted pass/rush or a situational pair, oriented z-scores."""
    key: str
    label: str
    source: str  # adjusted | situational
    topic: str
    unit: Optional[str] = None
    offense_side: str
    defense_side: str
    offense_abbr: str
    defense_abbr: str
    off_value: Optional[float] = None
    def_value: Optional[float] = None
    off_z: Optional[float] = None
    def_z: Optional[float] = None
    gap: Optional[float] = None
    verdict: Optional[Verdict] = None
    flag: Optional[str] = None
    row: TapeRow


class AdjustedUnit(BaseModel):
    unit: str
    label: str
    off_adjusted: Optional[float] = None
    off_raw: Optional[float] = None
    off_rank: Optional[int] = None
    off_n: Optional[int] = None
    def_adjusted: Optional[float] = None
    def_raw: Optional[float] = None
    def_rank: Optional[int] = None
    def_n: Optional[int] = None


class AdjustedTeam(BaseModel):
    side: str
    abbr: str
    units: list[AdjustedUnit]


class AdjustedBlock(BaseModel):
    rank_of: int
    n_games: Optional[int] = None
    cutoff: Optional[str] = None
    away: AdjustedTeam
    home: AdjustedTeam


class Projection(BaseModel):
    model_key: str
    margin_home: float
    margin_lo: float
    margin_hi: float
    p_home: float
    p_lo: float
    p_hi: float
    fit_cutoff: Optional[str] = None
    n_train_games: Optional[int] = None
    # stored points model (15.1-15); null when the week's fit carries no total model
    total_pts: Optional[float] = None
    home_pts: Optional[float] = None
    away_pts: Optional[float] = None
    total_lo: Optional[float] = None
    total_hi: Optional[float] = None


class Market(BaseModel):
    p_home_no_vig: Optional[float] = None   # None when only a total line is known (SRV-WR-04)
    total_line: Optional[float] = None
    ml_home: Optional[int] = None
    ml_away: Optional[int] = None
    source: Optional[str] = None
    fetched_at: Optional[str] = None
    edge_pp: Optional[float] = None


class Driver(BaseModel):
    key: str
    points: float
    team_points: float
    team_abbr: str
    opp_abbr: str
    text: Optional[str] = None


class Track(BaseModel):
    n: Optional[int] = None
    first_season: Optional[int] = None
    last_season: Optional[int] = None
    skill_vs_market: Optional[float] = None
    ci_lo: Optional[float] = None
    ci_hi: Optional[float] = None
    beats_market: Optional[bool] = None
    run_id: Optional[int] = None
    finished_at: Optional[str] = None


class OutlookPayload(BaseModel):
    game_id: str
    season: int
    season_type: str
    window: str
    windows: list[WindowOption]
    games_completed: int
    away: TeamInfo
    home: TeamInfo
    tiles: list[OutlookTile]
    tape: list[TapeGroup]
    verdict: Verdict
    t6: Optional[str] = None
    pinned_keys: list[str]
    attribution: Attribution
    # Phase 15 (R-06): additive and optional, so older payloads and hidden cases are unchanged.
    takeaway: Optional[str] = None
    unit_matchups: Optional[list[UnitMatchup]] = None
    adjusted: Optional[AdjustedBlock] = None
    projection: Optional[Projection] = None
    market: Optional[Market] = None
    drivers: Optional[list[Driver]] = None
    track: Optional[Track] = None
    track_text: Optional[str] = None


class OutlookResponse(BaseModel):
    outlook: Optional[OutlookPayload] = None


# ------------------------------------------------------------------ admin import report

class ImportAsset(BaseModel):
    dataset: str
    partition: str
    state: str
    row_count: Optional[int] = None
    generation: int
    activated_at: Optional[str] = None
    upstream_seen_at: Optional[str] = None


class ImportReportResponse(BaseModel):
    assets: list[ImportAsset]
    identity: Optional[dict[str, dict[str, int]]] = None
