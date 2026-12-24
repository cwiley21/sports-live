import { api } from './client';

// NBA analytics API types and client. Mirrors src/api/nba_schemas.py on purpose and does not import
// from the NFL API module, so a change to the NFL types can never break the NBA ones.

export type SeasonType = 'REG' | 'POST' | 'BOTH';
export type WindowId = 'season' | 'l5' | 'l10';
export type PinScope = 'player' | 'team';

/** Row sources the NBA UI may render. Anything else (for example Sportradar) is dropped (T-14-63). */
export type NbaSource = 'nba_stats' | 'derived';

/** Groups that only exist for the whole season (removed under L5 / L10). */
export type SeasonOnlyGroup = 'onoff' | 'lineups' | 'shots';

export interface QueryParams {
  season?: number | null;
  seasonType?: SeasonType;
  window?: WindowId;
}

export interface WindowOption {
  id: WindowId;
  text: string;
  accessible: string;
  selected: boolean | null;
}

export interface Attribution {
  nba_stats: boolean;
  derived_calc_version: number | null;
  source_as_of: string | null;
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

export type MetricDirection = 'higher_better' | 'lower_better' | 'descriptive';

export interface LeagueDistribution {
  mean: number;
  sd: number;
  min: number;
  max: number;
}

/** One metric row for a player or a team. Team rows also carry rank, delta, better and z. */
export interface MetricRow {
  key: string;
  label: string;
  group: string;
  value: number | null;
  unit: string;
  format: string;
  n: number | null;
  n_unit: string | null;
  direction: MetricDirection | string;
  periods: string[];
  source: NbaSource;
  calc_version: number | null;
  peer_avg: number | null;
  league_avg: number | null;
  peer_avg_pct: number | null;
  league_avg_pct: number | null;
  percentile: number | null;
  cohort_size: number | null;
  cohort_floor: number | null;
  cohort_unit: string | null;
  rank: number | null;
  rank_of: number | null;
  rank_order: string | null;
  delta: number | null;
  better: boolean | null;
  z: number | null;
  below_floor: boolean;
  definition: string;
  cohort_text: string | null;
  source_text: string;
  status: string;
  source_as_of: string | null;
  league_distribution: LeagueDistribution | null;
}

/** Team rows use the same shape as player rows in the NBA API. */
export type TeamRow = MetricRow;

export interface MetricGroup {
  key: string;
  label: string;
  rows: MetricRow[];
  source_text: string | null;
}

export interface FormPoint {
  date: string | null;
  opp_abbr: string | null;
  value: number | null;
  n: number | null;
  in_window: boolean | null;
}

export interface FormSeries {
  key: string;
  source: NbaSource;
  calc_version: number | null;
  points: FormPoint[];
  league_band: Record<string, number | null> | null;
}

export interface PlayerInfo {
  espn_id: string | null;
  name: string | null;
  position: string | null;
  position_group: string | null;
  jersey: string | null;
  headshot: string | null;
  team: TeamInfo | null;
}

export interface ShotZone {
  zone: string;
  fgm: number;
  fga: number;
  pct: number;
  league_pct: number | null;
  delta: number | null;
}

export interface ShotPoint {
  x: number;
  y: number;
  made: boolean;
}

export interface ShotsBlock {
  zones: ShotZone[];
  status: string;
  points_available: boolean;
  season_only: boolean;
  /** Feed the shots came from. Missing on older API versions, which only had stats.nba.com. */
  source?: string;
}

export interface LineupPlayer {
  name: string;
  espn_id: string | null;
}

export interface LineupRow {
  group_id: string;
  team_id: string | null;
  team_abbr: string | null;
  players: LineupPlayer[];
  minutes: number | null;
  net: number | null;
  off: number | null;
  /** JSON key is "def" (a Python keyword on the server side). */
  def: number | null;
  team_net: number | null;
}

export interface QuadrantTeam {
  id: string;
  abbr: string;
  team: TeamInfo;
  off_value: number | null;
  def_value: number | null;
  off_rank: number | null;
  def_rank: number | null;
  n: number | null;
  usable: boolean;
  source: NbaSource;
  source_as_of: string | null;
}

export interface NbaLeagueTeam extends QuadrantTeam {
  games: number | null;
  early_sample: boolean;
  net: number | null;
  net_rank: number | null;
}

export interface LeaderRow {
  rank: number;
  player_id: string | number | null;
  espn_id: string | null;
  name: string;
  team_abbr: string | null;
  value: number | null;
  games: number | null;
}

export interface LeaderCategory {
  key: 'ppg' | 'ts_pct' | 'apg' | 'rpg';
  label: string;
  format: 'decimal1' | 'percent1';
  rank_of: number;
  rows: LeaderRow[];
}

export interface LeadersBlock {
  floor_minutes: number;
  floor_text: string;
  categories: LeaderCategory[];
}

export interface NbaLeagueResponse {
  sport: 'nba';
  season: number | null;
  season_label: string | null;
  season_type: SeasonType;
  window: WindowId;
  windows: WindowOption[];
  rank_of: number;
  teams: NbaLeagueTeam[];
  source: NbaSource | null;
  source_as_of: string | null;
  attribution: unknown;
  leaders: LeadersBlock | null;
}

// Field names match the NFL roster types so the existing TeamRoster component can be reused.
export interface RosterRow {
  espn_id: string;
  name: string;
  position: string | null;
  headshot: string | null;
  headline_metric: string;
  unit: string;
  value: number | null;
  format: string;
  peer_avg: number | null;
  n: number | null;
  n_unit: string | null;
  source: NbaSource;
  calc_version: number | null;
}

export interface RosterGroup {
  key: string;
  label: string;
  source: NbaSource;
  calc_version: number | null;
  source_text: string;
  floor: number | null;
  rows: RosterRow[];
}

export interface PlayerAdvanced {
  espn_id: string;
  player: PlayerInfo | null;
  season: number | null;
  season_label: string | null;
  seasons: number[];
  season_type: SeasonType;
  window: WindowId;
  windows: WindowOption[];
  games_completed: number;
  groups: MetricGroup[];
  tile_keys: string[];
  pinned_keys: string[];
  form: FormSeries | null;
  shots: ShotsBlock | null;
  lineups: LineupRow[];
  takeaways: Record<string, string | null>;
  season_only_groups: SeasonOnlyGroup[];
  has_usable_group: boolean;
  attribution: Attribution;
}

export interface NbaTeamPage {
  team: TeamInfo;
  season: number | null;
  season_label: string | null;
  seasons: number[];
  season_type: SeasonType;
  window: WindowId;
  windows: WindowOption[];
  games_completed: number;
  window_games: number;
  groups: MetricGroup[];
  tile_keys: string[];
  pinned_keys: string[];
  teams: QuadrantTeam[];
  shots: ShotsBlock | null;
  lineups: LineupRow[];
  roster: RosterGroup[];
  takeaways: Record<string, string | null>;
  season_only_groups: SeasonOnlyGroup[];
  has_usable_group: boolean;
  attribution: Attribution;
}

export interface PlayerShots {
  espn_id: string;
  season: number | null;
  season_type: SeasonType;
  count: number;
  points: ShotPoint[];
}

const ALLOWED_SOURCES: readonly string[] = ['nba_stats', 'derived'];

/**
 * Defence in depth to the server's source guard: drop any row whose source is not nba_stats or
 * derived before it can reach React state (T-14-63). A row without a source is dropped too.
 */
export function filterAllowed<T extends { source?: string | null }>(rows: readonly T[] | null | undefined): T[] {
  if (!rows) return [];
  return rows.filter((r) => typeof r.source === 'string' && ALLOWED_SOURCES.includes(r.source));
}

const cleanGroups = (groups: MetricGroup[] | undefined): MetricGroup[] =>
  (groups ?? []).map((g) => ({ ...g, rows: filterAllowed(g.rows) }));

const cleanRoster = (roster: RosterGroup[] | undefined): RosterGroup[] =>
  filterAllowed(roster).map((g) => ({ ...g, rows: filterAllowed(g.rows) }));

const cleanPlayer = (p: PlayerAdvanced): PlayerAdvanced => ({
  ...p,
  groups: cleanGroups(p.groups),
  form: p.form && ALLOWED_SOURCES.includes(p.form.source) ? p.form : null,
});

const cleanTeam = (t: NbaTeamPage): NbaTeamPage => ({
  ...t,
  groups: cleanGroups(t.groups),
  teams: filterAllowed(t.teams),
  roster: cleanRoster(t.roster),
});

/** Maps camelCase seasonType to the backend season_type query param (REG|POST|BOTH). */
const toParams = (p: QueryParams = {}) => ({
  season: p.season ?? undefined,
  season_type: p.seasonType,
  window: p.window,
});

const BASE = '/analytics/nba';

/** Mirrors src/api/nba_schemas.py NbaOutlook* (plan 15.1-15). */
export interface NbaOutlookTeam {
  team_id: string;
  abbr: string | null;
  off_rating_raw: number | null;
  def_rating_raw: number | null;
  net_rating_raw: number | null;
  off_rating_adj: number;
  def_rating_adj: number;
  net_rating_adj: number;
  pace: number | null;
  games: number;
}

export interface NbaOutlookAdjusted {
  n_games: number | null;
  cutoff: string;
  home: NbaOutlookTeam;
  away: NbaOutlookTeam;
}

export interface NbaOutlookProjection {
  possessions: number;
  home_pts: number;
  away_pts: number;
  margin_home: number;
  total: number;
  margin_lo: number | null;
  margin_hi: number | null;
  total_lo: number | null;
  total_hi: number | null;
}

export interface NbaOutlookMarket {
  total_line: number | null;
  p_home_no_vig: number | null;
  source: string | null;
  fetched_at: string | null;
}

export interface NbaOutlookResponse {
  adjusted: NbaOutlookAdjusted | null;
  projection: NbaOutlookProjection | null;
  market: NbaOutlookMarket | null;
}

export const nbaAnalyticsAPI = {
  /** All 30 NBA teams (static display info) for team search. */
  teams: () => api.get<TeamInfo[]>(`${BASE}/teams`).then((r) => r.data),
  /** Public: GET /analytics/nba/league. Teams are filtered to nba_stats/derived rows client-side too. */
  league: (p: { window?: 'season' | 'l5'; season?: number } = {}) =>
    api
      .get<NbaLeagueResponse>(`${BASE}/league`, { params: { window: p.window, season: p.season } })
      .then((r) => ({ ...r.data, teams: filterAllowed(r.data.teams) })),
  playerAdvanced: (espnId: string, p: QueryParams = {}) =>
    api
      .get<PlayerAdvanced>(`${BASE}/players/${encodeURIComponent(espnId)}/advanced`, { params: toParams(p) })
      .then((r) => cleanPlayer(r.data)),
  team: (teamId: string, p: QueryParams = {}) =>
    api
      .get<NbaTeamPage>(`${BASE}/teams/${encodeURIComponent(teamId)}`, { params: toParams(p) })
      .then((r) => cleanTeam(r.data)),
  /** Makes-and-misses points; the zone view is served inside playerAdvanced. */
  shots: (espnId: string, p: Pick<QueryParams, 'season' | 'seasonType'> = {}) =>
    api
      .get<PlayerShots>(`${BASE}/players/${encodeURIComponent(espnId)}/shots`, {
        params: { season: p.season ?? undefined, season_type: p.seasonType },
      })
      .then((r) => r.data),
  /** Public: opponent-adjusted pregame matchup for one game (ESPN game id). */
  outlook: (espnId: string) =>
    api.get<NbaOutlookResponse>(`${BASE}/games/${encodeURIComponent(espnId)}/outlook`).then((r) => r.data),
  // The sport is implicit in the path; the server defaults it to "nba".
  getPins: (scope: PinScope) =>
    api.get<{ metric_keys: string[] }>(`${BASE}/pins`, { params: { scope } }).then((r) => r.data.metric_keys),
  putPins: (scope: PinScope, keys: string[]) =>
    api
      .put<{ metric_keys: string[] }>(`${BASE}/pins`, { sport: 'nba', scope, metric_keys: keys })
      .then((r) => r.data.metric_keys),
};
