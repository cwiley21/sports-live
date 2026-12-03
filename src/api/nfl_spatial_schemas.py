"""Response models for the NFL spatial endpoints. Allowlist of aggregate fields only (D-09)."""
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from src.api.nfl_schemas import Attribution


class PassRushSubject(BaseModel):
    kind: str
    key: str


class PassRushBucket(BaseModel):
    key: str
    label: str
    # None (not 0) for the rusher-count buckets of a season with no FTN charting (before 2022).
    dropbacks: Optional[int] = None
    attempts: Optional[int] = None
    completions: Optional[int] = None
    epa_sum: Optional[float] = None
    epa_per_dropback: Optional[float] = None
    pressure_dropbacks: Optional[int] = None
    pressure_n: Optional[int] = None


class PassRushTotals(BaseModel):
    dropbacks: int
    attempts: int
    completions: int
    epa_sum: float


class ChartingSummary(BaseModel):
    """Aggregate-only FTN charting summary for the subject (counts and an average, never per play)."""
    hash_l: Optional[int] = None
    hash_m: Optional[int] = None
    hash_r: Optional[int] = None
    most_common_hash: Optional[str] = None
    hash_tied: bool = False
    box_avg: Optional[float] = None
    box_n: int = 0


class PassRushResponse(BaseModel):
    subject: PassRushSubject
    season: int
    season_type: str
    seasons: list[int]
    available: bool = True
    last_completed_season: Optional[int] = None
    buckets: list[PassRushBucket]
    total: PassRushTotals
    league: list[PassRushBucket]
    league_total: PassRushTotals
    source_note: Optional[str] = None
    charting: Optional[ChartingSummary] = None
    attribution: Attribution


class ZoneSubject(BaseModel):
    kind: str
    key: str


class ZoneTotals(BaseModel):
    attempts: int
    completions: int
    epa_sum: float


class ThrowCell(BaseModel):
    lane: str
    depth: str
    lane_label: str
    depth_label: str
    attempts: int
    completions: int
    completion_pct: Optional[float] = None
    epa_sum: float
    epa_per_attempt: Optional[float] = None


class ThrowZonesResponse(BaseModel):
    subject: ZoneSubject
    season: int
    season_type: str
    seasons: list[int]
    available: bool
    last_completed_season: Optional[int] = None
    cells: list[ThrowCell]
    total: ZoneTotals
    league: list[ThrowCell]
    league_total: ZoneTotals
    season_in_progress: bool = False
    season_games_scored: Optional[int] = None
    attribution: Attribution


class GapBucket(BaseModel):
    key: str
    label: str
    location: Optional[str] = None
    gap: Optional[str] = None
    carries: int
    yards: float
    ypc: Optional[float] = None
    success_n: int
    success_pct: Optional[float] = None


class GapTotals(BaseModel):
    carries: int
    yards: float


class RunGapsResponse(BaseModel):
    subject: ZoneSubject
    season: int
    season_type: str
    seasons: list[int]
    available: bool
    last_completed_season: Optional[int] = None
    buckets: list[GapBucket]
    total: GapTotals
    league: list[GapBucket]
    league_total: GapTotals
    season_in_progress: bool = False
    season_games_scored: Optional[int] = None
    charting: Optional[ChartingSummary] = None
    attribution: Attribution


class RouteRow(BaseModel):
    route: str
    targets: int
    catches: int
    epa_sum: float
    epa_per_target: Optional[float] = None


class RouteTotals(BaseModel):
    targets: int
    catches: int
    epa_sum: float


class RoutesResponse(BaseModel):
    subject: ZoneSubject
    season: int
    season_type: str
    seasons: list[int]
    available: bool
    last_completed_season: Optional[int] = None
    routes: list[RouteRow]
    total: Optional[RouteTotals] = None
    source_note: Optional[str] = None
    attribution: Attribution


class DrivePlay(BaseModel):
    seq: Optional[int] = None
    play_type: str
    yards: Optional[float] = None
    start_yardline_100: Optional[float] = None
    down: Optional[int] = None
    distance: Optional[int] = None
    qtr: Optional[int] = None
    is_penalty: bool = False
    is_turnover: bool = False
    scoring_play: bool = False


class DriveItem(BaseModel):
    drive_id: Optional[str] = None
    team: Optional[str] = None
    start_yardline_100: Optional[float] = None
    start_qtr: Optional[int] = None
    result: Optional[str] = None
    plays_n: int
    yards: Optional[float] = None
    is_score: bool = False
    plays: list[DrivePlay]
    end_yardline_100: Optional[float] = Field(
        default=None,
        description=("Yards to the opponent end zone where the drive ended. Stored: 0 for an offensive "
                     "touchdown, else last snap yardline_100 minus yards_gained, clamped 0..100. ESPN: last "
                     "play end.yardsToEndzone. Kicks and turnover returns end at the last snap line, not the "
                     "return spot. Null when unknown."))
    start_clock: Optional[str] = Field(default=None, description="m:ss left in the quarter at the first snap; null when unknown.")


class DriveTeams(BaseModel):
    home: Optional[str] = None
    away: Optional[str] = None


class DriveTotals(BaseModel):
    drives: int
    plays: int
    unassigned_plays: int = 0
    source_plays: int = 0


class DriveChartResponse(BaseModel):
    espn_game_id: str
    source: str
    live: bool
    live_verified: bool
    teams: DriveTeams
    drives: list[DriveItem]
    totals: DriveTotals
    source_note: Optional[str] = None


class CoverageBucket(BaseModel):
    key: str
    label: str
    # None for the rusher buckets of a coverage with no charted rows.
    dropbacks: Optional[int] = None
    attempts: Optional[int] = None
    completions: Optional[int] = None
    sacks: Optional[int] = None
    interceptions: Optional[int] = None
    epa_sum: Optional[float] = None
    epa_per_dropback: Optional[float] = None


class CoverageItem(BaseModel):
    key: str
    label: str
    not_charted: int
    charted_dropbacks: int
    man_zone: Optional[Literal["man", "zone"]] = None
    man_dropbacks: int
    zone_dropbacks: int
    dropbacks: int
    usage_share: Optional[float] = None
    buckets: list[CoverageBucket]
    league_buckets: list[CoverageBucket]


class CoverageTotals(BaseModel):
    dropbacks: int
    attempts: int
    completions: int
    sacks: int
    interceptions: int
    epa_sum: float


class CoverageRange(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    from_: int = Field(alias="from")
    to: int


class CoverageRushResponse(BaseModel):
    subject: PassRushSubject
    season: int
    requested_season: Optional[int] = None
    fell_back: bool
    scope: Literal["season", "total"]
    season_range: Optional[CoverageRange] = None
    season_type: str
    seasons: list[int]
    coverage_seasons: list[int]
    last_coverage_season: Optional[int] = None
    last_completed_season: Optional[int] = None
    labels_charted: bool
    available: bool
    coverages: list[CoverageItem]
    unlabelled_dropbacks: int
    total: CoverageTotals
    league_total: CoverageTotals
    source_note: Optional[str] = None
    charting: Optional[ChartingSummary] = None
    attribution: Attribution
