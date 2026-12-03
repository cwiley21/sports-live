import { api } from './client';

export type SeasonType = 'REG' | 'POST' | 'BOTH';
export type WindowId = 'season' | 'l5' | 'l10';
export type PinScope = 'player' | 'team';

export interface QueryParams {
  season?: number | null;
  seasonType?: SeasonType;
  window?: WindowId;
}

export interface WindowOption {
  id: WindowId;
  text: string;
  accessible: string;
  selected: boolean;
}

export interface Attribution {
  nflverse: boolean;
  ngs: boolean;
  ftn: boolean;
  source_as_of: string | null;
}

export type PassRushBucketKey = '3_or_fewer' | '4' | '5_plus' | 'not_charted';
export type PassRushSide = 'defense' | 'offense';

/** Matches src/api/nfl_spatial_schemas.py PassRushBucket. Nulls mean "not charted", never 0. */
export interface PassRushBucket {
  key: PassRushBucketKey;
  label: string;
  dropbacks: number | null;
  attempts: number | null;
  completions: number | null;
  epa_sum: number | null;
  epa_per_dropback: number | null;
  pressure_dropbacks: number | null;
  pressure_n: number | null;
}

export interface PassRushTotals {
  dropbacks: number;
  attempts: number;
  completions: number;
  epa_sum: number;
}

export interface PassRushResponse {
  subject: { kind: string; key: string };
  season: number;
  season_type: string;
  seasons: number[];
  available: boolean;
  last_completed_season: number | null;
  buckets: PassRushBucket[];
  total: PassRushTotals;
  league: PassRushBucket[];
  league_total: PassRushTotals;
  source_note: string | null;
  charting?: ChartingSummary | null;
  attribution: Attribution;
}

export interface PassRushParams {
  season?: number | null;
  seasonType?: SeasonType;
  side?: PassRushSide;
}

function passRushQuery(p: PassRushParams, withSide: boolean) {
  const out: Record<string, string | number> = {};
  if (p.season != null) out.season = p.season;
  if (p.seasonType) out.season_type = p.seasonType;
  if (withSide && p.side) out.side = p.side;
  return out;
}

export type CoverageBucketKey = '3_or_fewer' | '4' | '5_plus' | 'not_charted';

/** Matches src/api/nfl_spatial_schemas.py CoverageBucket. Nulls mean "not available", never 0. */
export interface CoverageBucket {
  key: CoverageBucketKey;
  label: string;
  dropbacks: number | null;
  attempts: number | null;
  completions: number | null;
  sacks: number | null;
  interceptions: number | null;
  epa_sum: number | null;
  epa_per_dropback: number | null;
}

export interface CoverageItem {
  key: string;
  label: string;
  not_charted: number;
  charted_dropbacks: number;
  man_zone: 'man' | 'zone' | null;
  man_dropbacks: number;
  zone_dropbacks: number;
  dropbacks: number;
  usage_share: number | null;
  buckets: CoverageBucket[];
  league_buckets: CoverageBucket[];
}

export interface CoverageTotals {
  dropbacks: number;
  attempts: number;
  completions: number;
  sacks: number;
  interceptions: number;
  epa_sum: number;
}

/** season_range serialises as `from` / `to`. */
export interface CoverageRange {
  from: number;
  to: number;
}

export interface CoverageRushResponse {
  subject: { kind: string; key: string };
  season: number;
  requested_season: number | null;
  fell_back: boolean;
  scope: 'season' | 'total';
  season_range: CoverageRange | null;
  season_type: string;
  seasons: number[];
  coverage_seasons: number[];
  last_coverage_season: number | null;
  last_completed_season: number | null;
  labels_charted: boolean;
  available: boolean;
  coverages: CoverageItem[];
  unlabelled_dropbacks: number;
  total: CoverageTotals;
  league_total: CoverageTotals;
  source_note: string | null;
  charting: ChartingSummary | null;
  attribution: Attribution;
}

export type CoverageSeasonValue = number | 'total';

export interface CoverageParams {
  season?: CoverageSeasonValue | null;
  seasonType?: SeasonType;
  side?: PassRushSide;
}

function coverageQuery(p: CoverageParams, withSide: boolean) {
  const out: Record<string, string | number> = {};
  if (p.season === 'total') out.scope = 'total';
  else if (p.season != null) out.season = p.season;
  if (p.seasonType) out.season_type = p.seasonType;
  if (withSide && p.side) out.side = p.side;
  return out;
}

/** Aggregate-only FTN charting summary (hash counts, average box). Nulls mean not charted. */
export interface ChartingSummary {
  hash_l: number | null;
  hash_m: number | null;
  hash_r: number | null;
  most_common_hash: 'L' | 'M' | 'R' | null;
  hash_tied: boolean;
  box_avg: number | null;
  box_n: number;
}

export type SpatialSide = 'offense' | 'defense';

export interface FieldViewParams {
  season?: number | null;
  seasonType?: SeasonType;
  side?: SpatialSide;
  role?: 'passer' | 'receiver';
}

export type ThrowZoneLane = 'left' | 'middle' | 'right' | 'not_recorded';
export type ThrowZoneDepth = 'behind_los' | 'short' | 'intermediate' | 'deep' | 'not_recorded';

export interface ThrowCell {
  lane: ThrowZoneLane;
  depth: ThrowZoneDepth;
  lane_label: string;
  depth_label: string;
  attempts: number;
  completions: number;
  completion_pct: number | null;
  epa_sum: number;
  epa_per_attempt: number | null;
}

export interface ThrowZoneTotals {
  attempts: number;
  completions: number;
  epa_sum: number;
}

export interface ThrowZonesResponse {
  subject: { kind: string; key: string };
  season: number;
  season_type: string;
  seasons: number[];
  available: boolean;
  last_completed_season: number | null;
  season_in_progress: boolean;
  season_games_scored: number | null;
  cells: ThrowCell[];
  total: ThrowZoneTotals;
  league: ThrowCell[];
  league_total: ThrowZoneTotals;
  source_note?: string | null;
  attribution: Attribution;
}

export type GapBucketKey =
  | 'left_end'
  | 'left_tackle'
  | 'left_guard'
  | 'middle'
  | 'right_guard'
  | 'right_tackle'
  | 'right_end'
  | 'left_unknown_gap'
  | 'right_unknown_gap'
  | 'not_recorded';

export interface GapBucket {
  key: GapBucketKey;
  label: string;
  location: string | null;
  gap: string | null;
  carries: number;
  yards: number;
  ypc: number | null;
  success_n: number;
  success_pct: number | null;
}

export interface GapTotals {
  carries: number;
  yards: number;
}

export interface RunGapsResponse {
  subject: { kind: string; key: string };
  season: number;
  season_type: string;
  seasons: number[];
  available: boolean;
  last_completed_season: number | null;
  season_in_progress: boolean;
  season_games_scored: number | null;
  buckets: GapBucket[];
  total: GapTotals;
  league: GapBucket[];
  league_total: GapTotals;
  charting: ChartingSummary | null;
  attribution: Attribution;
}

export interface RouteRow {
  route: string;
  targets: number;
  catches: number;
  epa_sum: number;
  epa_per_target: number | null;
}

export interface RoutesResponse {
  subject: { kind: string; key: string };
  season: number;
  season_type?: string;
  seasons: number[];
  available: boolean;
  last_completed_season: number | null;
  routes: RouteRow[];
  total: { targets: number; catches: number; epa_sum: number } | null;
  source_note: string | null;
  attribution: Attribution;
}

export interface DrivePlay {
  seq: number | null;
  play_type: string;
  yards: number | null;
  start_yardline_100: number | null;
  down: number | null;
  distance: number | null;
  qtr: number | null;
  is_penalty: boolean;
  is_turnover: boolean;
  scoring_play: boolean;
}

export interface DriveItem {
  drive_id: string | null;
  team: string | null;
  start_yardline_100: number | null;
  end_yardline_100: number | null;
  start_qtr: number | null;
  start_clock: string | null;
  result: string | null;
  plays_n: number;
  yards: number | null;
  is_score: boolean;
  plays: DrivePlay[];
}

export interface DriveChartResponse {
  espn_game_id: string;
  source: string;
  live: boolean;
  live_verified: boolean;
  teams: { home: string | null; away: string | null };
  drives: DriveItem[];
  totals: { drives: number; plays: number; unassigned_plays: number; source_plays: number };
  source_note: string | null;
}

function fieldViewQuery(p: FieldViewParams, extra: 'side' | 'role' | 'none') {
  const out: Record<string, string | number> = {};
  if (p.season != null) out.season = p.season;
  if (p.seasonType) out.season_type = p.seasonType;
  if (extra === 'side' && p.side) out.side = p.side;
  if (extra === 'role' && p.role) out.role = p.role;
  return out;
}

export interface TeamInfo {
  id: string;
  abbr: string;
  name: string;
  color: string | null;
  alternate_color: string | null;
  logo: string | null;
  logo_dark: string | null;
}

/** Matches src/api/nfl_schemas.py (catalog DIRECTIONS). */
export type MetricDirection = 'higher_better' | 'lower_better' | 'descriptive';

export interface MetricRow {
  key: string;
  label: string;
  group: string;
  value: number | null;
  unit: string | null;
  format: string;
  n: number | null;
  n_unit: string | null;
  direction: MetricDirection;
  periods: string[];
  peer_avg: number | null;
  league_avg: number | null;
  percentile: number | null;
  cohort_size: number | null;
  cohort_floor: number | null;
  cohort_unit: string | null;
  rank: number | null;
  rank_of: number | null;
  definition: string | null;
  cohort_text: string | null;
  source_text: string | null;
  coverage_text: string | null;
  status: string | null;
  below_floor: boolean;
  peer_avg_pct: number | null;
  league_avg_pct: number | null;
  source_as_of: string | null;
}

export interface MetricGroup {
  id: 'efficiency' | 'passing' | 'receiving' | 'ngs' | string;
  title: string;
  rows: MetricRow[];
}

export interface FormPoint {
  date: string | null;
  opp_abbr: string | null;
  value: number | null;
  n: number | null;
  in_window: boolean;
}

export interface FormSeries {
  key: string;
  points: FormPoint[];
  league_band: { p25: number; p75: number; mean: number } | null;
}

export interface PlayerInfo {
  name: string;
  position: string | null;
  position_group: string | null;
  team: string | null;
}

export interface PlayerAdvanced {
  espn_id: string;
  player: PlayerInfo | null;
  seasons: number[];
  season: number | null;
  season_type: SeasonType;
  window: WindowId;
  windows: WindowOption[];
  games_completed: number;
  groups: MetricGroup[];
  tile_keys: string[];
  pinned_keys: string[];
  form: FormSeries | null;
  takeaways: { t1: string | null; t3: string | null };
  volume_takeaway?: string | null;
  /** True when season-only metrics are left out of this view (a flag, not display text). */
  season_only_note: boolean;
  has_usable_group: boolean;
  attribution: Attribution;
}

export interface LeagueDistribution {
  mean: number;
  sd: number;
  min: number;
  max: number;
}

export interface TeamRow {
  key: string;
  label: string;
  group: string;
  side: 'offense' | 'defense' | 'charting' | string;
  value: number | null;
  unit: string | null;
  format: string;
  n: number | null;
  n_unit: string | null;
  direction: MetricDirection;
  periods: string[];
  league_avg: number | null;
  delta: number | null;
  better: boolean | null;
  z: number | null;
  rank: number | null;
  rank_of: number | null;
  cohort_size: number | null;
  cohort_unit: string | null;
  league_distribution: LeagueDistribution | null;
  definition: string | null;
  cohort_text: string | null;
  source_text: string | null;
  coverage_text: string | null;
  status: string | null;
  source_as_of: string | null;
}

export interface LeagueTeamEntry {
  id: string;
  abbr: string;
  team: TeamInfo;
  off_value: number | null;
  def_value: number | null;
  off_rank: number | null;
  def_rank: number | null;
  n: number | null;
  source_as_of: string | null;
}

export interface NflLeagueTeam extends LeagueTeamEntry {
  games: number | null;
  early_sample: boolean;
  net: number | null;
  net_rank: number | null;
}

export interface NflLeagueResponse {
  sport: 'nfl';
  season: number | null;
  season_type: SeasonType;
  window: WindowId;
  windows: WindowOption[];
  rank_of: number;
  teams: NflLeagueTeam[];
  source_as_of: string | null;
  attribution: Attribution;
}

export interface RosterRow {
  espn_id: string;
  name: string;
  position: string | null;
  headshot: string | null;
  headline_metric: string | null;
  value: number | null;
  peer_avg: number | null;
  n: number | null;
  unit: string | null;
  format: string;
  n_unit: string | null;
}

export interface RosterGroup {
  key: 'QB' | 'RB' | 'REC' | string;
  label: string;
  rows: RosterRow[];
}

export type TendencyGroup = 'pace' | 'calling' | 'passing' | 'outcomes';
export type TendencySide = 'offense' | 'defense';
export type RankOrder = 'best_first' | 'highest_first';

export type TendencyRow = Omit<TeamRow, 'side' | 'group'> & {
  side: TendencySide;
  group: TendencyGroup;
  source: 'pbp' | 'ftn';
  rank_order: RankOrder;
};

export interface TendencyCoverage {
  first_season: number;
  last_season: number;
  keys: string[];
}

export interface TendenciesBlock {
  rows: TendencyRow[];
  stands_out: string[];
  coverage: TendencyCoverage | null;
  season_only_note: boolean;
  takeaways: {
    t7: string | null;
    t8: {
      offense: Record<string, string | null>;
      defense: Record<string, string | null>;
    };
  };
}

export interface TeamPage {
  team: TeamInfo;
  season: number | null;
  seasons: number[];
  season_type: SeasonType;
  window: WindowId;
  windows: WindowOption[];
  games_completed: number;
  tile_keys: string[];
  pinned_keys: string[];
  rows: { offense: TeamRow[]; defense: TeamRow[]; charting: TeamRow[] };
  teams: LeagueTeamEntry[];
  roster: RosterGroup[];
  takeaways: { t4: string | null; t5: string | null };
  tendencies?: TendenciesBlock | null;
  /** True when season-only metrics are left out of this view (a flag, not display text). */
  season_only_note: boolean;
  has_usable_data: boolean;
  attribution: Attribution;
}

export interface OutlookTile {
  key: string;
  /** Which team the tile belongs to. */
  side: 'away' | 'home';
  /** Which unit of that team: its offense or its defense. */
  team_side: 'offense' | 'defense';
  abbr: string;
  team: TeamInfo;
  label: string;
  value: number | null;
  unit: string | null;
  format: string;
  delta: number | null;
  better: boolean | null;
  rank: number | null;
  rank_of: number | null;
  n: number | null;
  n_unit: string | null;
  source_as_of: string | null;
}

export interface OutlookTapeRow {
  key: string;
  defense_key: string;
  label: string;
  format: string;
  unit: string | null;
  away_value: number | null;
  home_value: number | null;
  away_z: number | null;
  home_z: number | null;
  [extra: string]: unknown;
}

export interface OutlookVerdict {
  text: string;
  verdict: string;
  side: string | null;
  gap: number | null;
}

export interface OutlookTapeGroup {
  key: string;
  label: string;
  offense_abbr: string;
  defense_abbr: string;
  offense_side: string;
  rows: OutlookTapeRow[];
  verdict: OutlookVerdict | null;
}

/** One unit-versus-unit pairing (R-06). z-scores are oriented so higher is better for that unit. */
export interface OutlookUnitMatchup {
  key: string;
  label: string;
  source: 'adjusted' | 'situational';
  topic: string;
  unit: string | null;
  offense_side: 'away' | 'home';
  defense_side: 'away' | 'home';
  offense_abbr: string;
  defense_abbr: string;
  off_value: number | null;
  def_value: number | null;
  off_z: number | null;
  def_z: number | null;
  gap: number | null;
  verdict: OutlookVerdict | null;
  /** Set when a strength meets a weakness (at least 0.5 SD each way). */
  flag: 'offense_over_defense' | 'defense_over_offense' | null;
  row: OutlookTapeRow;
}

export interface OutlookAdjustedUnit {
  unit: string;
  label: string;
  off_adjusted: number | null;
  off_raw: number | null;
  off_rank: number | null;
  off_n: number | null;
  def_adjusted: number | null;
  def_raw: number | null;
  def_rank: number | null;
  def_n: number | null;
}

export interface OutlookAdjustedTeam {
  side: 'away' | 'home';
  abbr: string;
  units: OutlookAdjustedUnit[];
}

export interface OutlookAdjusted {
  rank_of: number;
  n_games: number | null;
  cutoff: string | null;
  away: OutlookAdjustedTeam;
  home: OutlookAdjustedTeam;
}

export interface OutlookProjection {
  model_key: string;
  /** Projected home margin (home minus away), in points. */
  margin_home: number;
  margin_lo: number;
  margin_hi: number;
  /** Model home win probability (0 to 1) and its 80 percent range. */
  p_home: number;
  p_lo: number;
  p_hi: number;
  fit_cutoff: string | null;
  n_train_games: number | null;
  /** Projected total and each side's points (plan 15.1-15); absent on older servers. */
  total_pts?: number | null;
  home_pts?: number | null;
  away_pts?: number | null;
  total_lo?: number | null;
  total_hi?: number | null;
}

export interface OutlookMarket {
  /** Market total line, present only when the server has one. */
  total_line?: number | null;
  /** Vig-removed home win probability (0 to 1); null or absent when only a total line is known. */
  p_home_no_vig?: number | null;
  ml_home: number | null;
  ml_away: number | null;
  source: string | null;
  fetched_at: string | null;
  /** Model minus market, in percentage points. */
  edge_pp: number | null;
}

export interface OutlookDriver {
  key: string;
  points: number;
  team_points: number;
  team_abbr: string;
  opp_abbr: string;
  text: string | null;
}

export interface OutlookTrack {
  n: number | null;
  first_season: number | null;
  last_season: number | null;
  skill_vs_market: number | null;
  ci_lo: number | null;
  ci_hi: number | null;
  beats_market: boolean | null;
  run_id: number | null;
  finished_at: string | null;
}

export interface Outlook {
  game_id: string;
  season: number;
  season_type: 'REG';
  window: WindowId;
  windows: WindowOption[];
  games_completed: number;
  away: TeamInfo;
  home: TeamInfo;
  tiles: OutlookTile[];
  tape: OutlookTapeGroup[];
  verdict: OutlookVerdict | string | null;
  t6: string | null;
  pinned_keys: string[];
  attribution: Attribution;
  /** Phase 15 additions: all optional so an older payload still type-checks. */
  takeaway?: string | null;
  unit_matchups?: OutlookUnitMatchup[] | null;
  adjusted?: OutlookAdjusted | null;
  projection?: OutlookProjection | null;
  market?: OutlookMarket | null;
  drivers?: OutlookDriver[] | null;
  track?: OutlookTrack | null;
  track_text?: string | null;
}

export interface OutlookResponse {
  outlook: Outlook | null;
}

/** Live track record of one published model (plan 15-10 public route). Always carries the sample size `n`. */
export interface GameModelTrack {
  n: number;
  accuracy: number | null;
  accuracy_ci: (number | null)[];
  brier_skill: number | null;
  ci_lo: number | null;
  ci_hi: number | null;
  skill_ci_includes_zero: boolean | null;
  text: string;
}

export interface GameModelGrade {
  home_won: number;
  brier: number;
}

/** Stored backtest evidence behind a provisional record (plan 15.1-01). */
export interface GameModelBacktest {
  first_season: number | null;
  last_season: number | null;
  n_predictions: number | null;
  accuracy: number | null;
  accuracy_ci: (number | null)[];
  brier: number | null;
  skill_vs_market: number | null;
  skill_ci: (number | null)[];
  n_common: number | null;
  market_compared: boolean;
}

/** Which record the card shows: the live track record or the provisional backtest record. */
export interface GameModelRecord {
  mode: 'live' | 'provisional';
  label: string | null;
  threshold: number;
  n_graded: number;
  backtest: GameModelBacktest | null;
  /** Plain-words disclosure when the owner published a model whose backtest trails the market. */
  disclosure?: string | null;
}

/**
 * One published model for one game. In the `pending` state every per-game field (`p_home`, `pred_margin`,
 * `market_prob`, `edge_pp`, `created_at`, `grade`) is null; `label`, `track` and the identity fields are filled.
 */
export interface GameModel {
  model_key: string;
  display_name: string;
  variant: 'performance' | 'blended' | string;
  version: number;
  uses_weather: boolean;
  label: string;
  p_home: number | null;
  pred_margin: number | null;
  market_prob: number | null;
  edge_pp: number | null;
  created_at: string | null;
  grade: GameModelGrade | null;
  track: GameModelTrack;
  record: GameModelRecord;
  /** NBA only: a labelled preview before the official prediction exists. Never graded. */
  preview?: GameModelPreview | null;
}

export interface GameModelPreview {
  p_home: number;
  source: 'preview';
  hint: string;
}

export interface GameModelsResponse {
  state: 'no_model_yet' | 'pending' | 'ok';
  models: GameModel[];
}

export type SlateSource = 'preview' | 'official' | 'replayed';

export interface SlateRow {
  game_id: string;
  espn_id: string | null;
  away_abbr: string | null;
  away_name: string | null;
  home_abbr: string | null;
  home_name: string | null;
  kickoff_utc: string | null;
  status: 'scheduled' | 'final';
  home_score: number | null;
  away_score: number | null;
  pick_abbr: string | null;
  /** Percent, 0-100 (as sent by the server). */
  win_pct: number | null;
  market_pct: number | null;
  edge_pts: number | null;
  edge_highlight: boolean;
  why: string | null;
  source: SlateSource | null;
  result: 'correct' | 'missed' | 'none' | 'no_pick' | null;
  result_text: string | null;
}

export interface SlateLiveTile {
  won: number;
  lost: number;
  n: number;
  accuracy_pct: number | null;
  provisional: boolean;
  empty: boolean;
}

export interface SlateBacktestTile {
  accuracy_pct: number | null;
  n: number;
  skill: number | null;
  window: string;
  provisional_label: string | null;
}

export interface SlateRecord {
  live: SlateLiveTile;
  backtest: SlateBacktestTile;
  disclosure: string | null;
}

export interface SlateResponse {
  season: number;
  week: number;
  model: { display_name: string; version: number; label: string; provisional: boolean } | null;
  reason: 'no_published_model' | null;
  record: SlateRecord | null;
  rows: SlateRow[];
  preview_hint: string;
  provisional_help: string;
}

/** NFL schedule for the Analytics week selector (src/api/nfl_schedule.py). */
export interface ScheduleWeek {
  week: number;
  season_type: string;
  /** "Week 7", or "Wild Card" / "Divisional" / "Conference" / "Super Bowl" for the postseason. */
  label: string;
  n_games: number;
}

export interface ScheduleSeason {
  season: number;
  weeks: ScheduleWeek[];
}

export interface ScheduleWeeks {
  current: { season: number; week: number } | null;
  seasons: ScheduleSeason[];
}

export interface ScheduleGame {
  game_id: string;
  /** Null when the game is not linked to ESPN yet: it cannot open the predictions panel. */
  espn_id: string | null;
  home: string | null;
  away: string | null;
  kickoff_utc: string | null;
  gameday: string | null;
  /** "time" when kickoff_utc is known, "date" when only the game day is. */
  kickoff_precision: 'time' | 'date' | null;
  home_score: number | null;
  away_score: number | null;
  status: 'final' | 'scheduled';
}

export interface WeekGames {
  season: number;
  week: number;
  season_type: string | null;
  label: string | null;
  games: ScheduleGame[];
}

export interface GameLookup {
  game_id: string;
  season: number;
  week: number;
}

/** Maps camelCase seasonType to the backend season_type query param (REG|POST|BOTH). */
const toParams = (p: QueryParams = {}) => ({
  season: p.season ?? undefined,
  season_type: p.seasonType,
  window: p.window,
});

const BASE = '/analytics/nfl';

export const nflAnalyticsAPI = {
  teamPassRush(teamId: string, p: PassRushParams = {}) {
    return api
      .get<PassRushResponse>(`${BASE}/teams/${encodeURIComponent(teamId)}/pass-rush`, {
        params: passRushQuery(p, true),
      })
      .then((r) => r.data);
  },
  playerPassRush(espnId: string, p: PassRushParams = {}) {
    return api
      .get<PassRushResponse>(`${BASE}/players/${encodeURIComponent(espnId)}/pass-rush`, {
        params: passRushQuery(p, false),
      })
      .then((r) => r.data);
  },
  teamCoveragePassRush(teamId: string, p: CoverageParams = {}) {
    return api
      .get<CoverageRushResponse>(`${BASE}/teams/${encodeURIComponent(teamId)}/coverage-pass-rush`, {
        params: coverageQuery(p, true),
      })
      .then((r) => r.data);
  },
  playerCoveragePassRush(espnId: string, p: CoverageParams = {}) {
    return api
      .get<CoverageRushResponse>(`${BASE}/players/${encodeURIComponent(espnId)}/coverage-pass-rush`, {
        params: coverageQuery(p, false),
      })
      .then((r) => r.data);
  },
  throwZonesTeam(teamId: string, p: FieldViewParams = {}) {
    return api
      .get<ThrowZonesResponse>(`${BASE}/teams/${encodeURIComponent(teamId)}/throw-zones`, {
        params: fieldViewQuery(p, 'side'),
      })
      .then((r) => r.data);
  },
  throwZonesPlayer(espnId: string, p: FieldViewParams = {}) {
    return api
      .get<ThrowZonesResponse>(`${BASE}/players/${encodeURIComponent(espnId)}/throw-zones`, {
        params: fieldViewQuery(p, 'role'),
      })
      .then((r) => r.data);
  },
  runGapsTeam(teamId: string, p: FieldViewParams = {}) {
    return api
      .get<RunGapsResponse>(`${BASE}/teams/${encodeURIComponent(teamId)}/run-gaps`, {
        params: fieldViewQuery(p, 'side'),
      })
      .then((r) => r.data);
  },
  runGapsPlayer(espnId: string, p: FieldViewParams = {}) {
    return api
      .get<RunGapsResponse>(`${BASE}/players/${encodeURIComponent(espnId)}/run-gaps`, {
        params: fieldViewQuery(p, 'none'),
      })
      .then((r) => r.data);
  },
  routesPlayer(espnId: string, p: FieldViewParams = {}) {
    return api
      .get<RoutesResponse>(`${BASE}/players/${encodeURIComponent(espnId)}/routes`, {
        params: fieldViewQuery(p, 'none'),
      })
      .then((r) => r.data);
  },
  gameDrives(gameId: string) {
    return api
      .get<DriveChartResponse>(`${BASE}/games/${encodeURIComponent(gameId)}/drives`)
      .then((r) => r.data);
  },
  /** All 32 NFL teams (static display info) for team search. */
  teams: () => api.get<TeamInfo[]>(`${BASE}/teams`).then((r) => r.data),
  /** Public: GET /analytics/nfl/league. Every team with offense, defense, net and ranks. */
  league: (p: { window?: 'season' | 'l5'; season?: number } = {}) =>
    api
      .get<NflLeagueResponse>(`${BASE}/league`, { params: { window: p.window, season: p.season } })
      .then((r) => r.data),
  playerAdvanced: (espnId: string, p: QueryParams = {}) =>
    api
      .get<PlayerAdvanced>(`${BASE}/players/${encodeURIComponent(espnId)}/advanced`, { params: toParams(p) })
      .then((r) => r.data),
  team: (teamId: string, p: QueryParams = {}) =>
    api
      .get<TeamPage>(`${BASE}/teams/${encodeURIComponent(teamId)}`, { params: toParams(p) })
      .then((r) => r.data),
  outlook: (gameId: string, window?: WindowId) =>
    api
      .get<OutlookResponse>(`${BASE}/games/${encodeURIComponent(gameId)}/outlook`, { params: { window } })
      .then((r) => r.data),
  /** Public: published model predictions for one game (ESPN game id). Always 200; see `state`. */
  models: (gameId: string) =>
    api.get<GameModelsResponse>(`${BASE}/games/${encodeURIComponent(gameId)}/models`).then((r) => r.data),
  /** Public: GET /analytics/nfl/slate. One NFL week with pick, win %, market %, edge, why and result per game. */
  getSlate: (season: number, week: number) =>
    api.get<SlateResponse>(`${BASE}/slate`, { params: { season, week } }).then((r) => r.data),
  scheduleWeeks: () => api.get<ScheduleWeeks>(`${BASE}/weeks`).then((r) => r.data),
  weekGames: (season: number, week: number) =>
    api.get<WeekGames>(`${BASE}/games`, { params: { season, week } }).then((r) => r.data),
  lookupGame: (espnId: string) =>
    api.get<GameLookup>(`${BASE}/games/lookup`, { params: { espn_id: espnId } }).then((r) => r.data),
  getPins: (scope: PinScope) =>
    api
      .get<{ metric_keys: string[] }>(`${BASE}/pins`, { params: { sport: 'nfl', scope } })
      .then((r) => r.data.metric_keys),
  putPins: (scope: PinScope, keys: string[]) =>
    api
      .put<{ metric_keys: string[] }>(`${BASE}/pins`, { sport: 'nfl', scope, metric_keys: keys })
      .then((r) => r.data.metric_keys),
};
