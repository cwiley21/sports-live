import { apiClient } from './client';
import type { CalibrationBinProps } from '../components/lab/CalibrationChart';

export interface ScoreContextEntry {
  spread_move?: number | null;
  total_move?: number | null;
  rest_edge?: string | null;
  roof?: string | null;
  weather?: {
    temp_f: number | null;
    wind_mph: number | null;
    precip_prob: number | null;
    lead_label?: string | null;
  } | null;
}

export interface OddsHistoryPoint {
  t: string;
  spread: number | null;
  home_ml: number | null;
  away_ml: number | null;
  home_implied: number | null;
  total: number | null;
}

export interface InjuryTrendItem {
  name: string;
  team: string;
  pos: string;
  detail: string;
  history: { status: string; detail: string; pos: string; date: string }[];
}

export interface TrendRecordAts {
  w: number;
  l: number;
  p: number;
  pct: number | null;
}

export interface TrendRecordOu {
  o: number;
  u: number;
  p: number;
  over_pct: number | null;
}

export interface TrendBucket {
  games: number;
  ats: TrendRecordAts;
  ou: TrendRecordOu;
}

export interface TeamTrendsSide {
  team: string;
  season_span: string;
  games: number;
  overall: TrendBucket;
  splits: {
    home: TrendBucket;
    away: TrendBucket;
    favorite: TrendBucket;
    underdog: TrendBucket;
    dome: TrendBucket;
    outdoors: TrendBucket;
    rest_edge: TrendBucket;
    short_rest: TrendBucket;
  };
}

export interface NflGameContext {
  venue: {
    roof: string | null;
    surface: string | null;
    stadium_id: string | null;
    div_game: boolean;
    home_team: string | null;
    away_team: string | null;
    home_rest: number | null;
    away_rest: number | null;
  } | null;
  weather: {
    lead_label: string | null;
    temp_f: number | null;
    wind_mph: number | null;
    precip_prob: number | null;
    source: string | null;
  } | null;
  odds_history: OddsHistoryPoint[];
  odds_summary: {
    open_spread: number | null;
    curr_spread: number | null;
    spread_delta: number | null;
    open_home_ml: number | null;
    curr_home_ml: number | null;
    open_away_ml: number | null;
    curr_away_ml: number | null;
    implied_delta_pp: number | null;
    open_total: number | null;
    curr_total: number | null;
    total_delta: number | null;
  } | null;
  injuries: InjuryTrendItem[];
  h2h: {
    season: number;
    week: number;
    away_team: string;
    home_team: string;
    away_score: number;
    home_score: number;
  }[];
  team_trends?: {
    away: TeamTrendsSide | null;
    home: TeamTrendsSide | null;
  } | null;
}

export interface RatingTrajectoryPoint {
  week: number;
  label: string;
  pass_off: number | null;
  pass_def: number | null;
  rush_off: number | null;
  rush_def: number | null;
  net_epa: number;
  net_rank: number;
  rank_of: number;
}

export interface RatingTrajectorySummary {
  current_week: number;
  current_net_epa: number;
  current_rank: number;
  rank_of: number;
  compare_week: number | null;
  net_delta_4w: number | null;
  rank_delta_4w: number | null;
}

export interface NflTeamRatingTrajectory {
  team: string;
  season: number | null;
  seasons: number[];
  points: RatingTrajectoryPoint[];
  summary: RatingTrajectorySummary | null;
}

export interface WinProbPlay {
  idx: number;
  qtr: number;
  sec_rem: number | null;
  home_wp: number;
  wpa: number;
  epa: number;
  team: string;
  play_type: string;
  yards_gained: number;
}

export interface WinProbDrive {
  drive: number;
  team: string;
  result: string;
  yards: number;
  plays: number;
}

export interface NflWinProb {
  available: boolean;
  home_team?: string;
  away_team?: string;
  start_home_wp?: number | null;
  peak_home_wp?: number | null;
  low_home_wp?: number | null;
  plays: WinProbPlay[];
  swings: WinProbPlay[];
  drives?: WinProbDrive[];
}

export interface PropInsight {
  open_line?: number;
  curr_line?: number;
  line_delta?: number;
  snapshots?: number;
  l5_hits?: number[];
  l5_count?: number;
  season_hits?: number;
  season_games?: number;
  opp_abbr?: string | null;
  opp_rank?: number;
  opp_rank_of?: number;
  opp_avg_allowed?: number;
  opp_pos?: string | null;
  h2h_avg?: number;
  h2h_games?: number;
}

export interface BaselineMetric {
  n: number;
  brier: number;
  logloss: number;
  accuracy: number;
}

export interface PublicLabModel {
  id: number;
  name: string;
  summary: string;
  target: string;
  version: number;
  status: 'live' | 'provisional' | 'benchmarked';
  n_graded: number;
  avg_brier: number | null;
}

export interface PublicModelLab {
  sport: 'nfl' | 'nba';
  seasons: number[];
  n_total: number;
  model: BaselineMetric | null;
  market: BaselineMetric | null;
  elo: BaselineMetric | null;
  always_home: BaselineMetric | null;
  bins: CalibrationBinProps[];
  models: PublicLabModel[];
  live: {
    n_graded: number;
    avg_brier: number | null;
    clv_status: string;
  };
}

export const gameInsightsAPI = {
  scoresContext: async (gameIds: string[]): Promise<{ games: Record<string, ScoreContextEntry> }> => {
    if (gameIds.length === 0) return { games: {} };
    const { data } = await apiClient.get<{ games: Record<string, ScoreContextEntry> }>('/analytics/scores-context', {
      params: { game_ids: gameIds.slice(0, 60).join(',') },
    });
    return data;
  },
  nflContext: async (espnGameId: string): Promise<NflGameContext> => {
    const { data } = await apiClient.get<NflGameContext>(`/analytics/nfl/games/${encodeURIComponent(espnGameId)}/context`);
    return data;
  },
  nflWinProb: async (espnGameId: string): Promise<NflWinProb> => {
    const { data } = await apiClient.get<NflWinProb>(`/analytics/nfl/games/${encodeURIComponent(espnGameId)}/win-prob`);
    return data;
  },
  nflTeamRatingTrajectory: async (teamAbbr: string, season?: number | null): Promise<NflTeamRatingTrajectory> => {
    const { data } = await apiClient.get<NflTeamRatingTrajectory>(
      `/analytics/nfl/teams/${encodeURIComponent(teamAbbr)}/rating-trajectory`,
      { params: season != null ? { season } : undefined },
    );
    return data;
  },
  propsInsights: async (sport: 'nfl' | 'nba' | 'mlb', gameId?: string): Promise<{ insights: Record<string, PropInsight> }> => {
    const { data } = await apiClient.get<{ insights: Record<string, PropInsight> }>('/analytics/props/insights', {
      params: gameId ? { sport, game_id: gameId } : { sport },
    });
    return data;
  },
  publicModelLab: async (sport: 'nfl' | 'nba'): Promise<PublicModelLab> => {
    const { data } = await apiClient.get<PublicModelLab>('/analytics/models/lab', { params: { sport } });
    return data;
  },
};
