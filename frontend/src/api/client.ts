import axios from 'axios';
import { apiPath, type SportId } from '../config/sports';
import { useAppStore } from '../store/appStore';

export const API_BASE_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000';

export const api = axios.create({
  baseURL: API_BASE_URL,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
});

let unauthorizedHandler: (() => void) | null = null;
export function setUnauthorizedHandler(fn: (() => void) | null) {
  unauthorizedHandler = fn;
}

api.interceptors.response.use(
  (response) => response,
  (error) => {
    const url: string = error?.config?.url ?? '';
    if (
      error?.response?.status === 401 &&
      !url.startsWith('/auth/') &&
      useAppStore.getState().authStatus === 'authenticated'
    ) {
      unauthorizedHandler?.();
    }
    return Promise.reject(error);
  },
);

export interface Team {
  id: string | null;
  name: string | null;
  abbreviation: string | null;
  score: number;
  logo?: string | null;
  logoDark?: string | null;
  displayName?: string | null;
  homeAway?: string | null;
  record?: string | null;
  color?: string | null;
  alternateColor?: string | null;
  linescores?: number[] | null;
}

export interface GameStatus {
  state: string | null;
  detail: string | null;
  description: string | null;
  period: number;
  clock: string;
}

export interface GameLine {
  details?: string | null;
  overUnder?: number | null;
  spread?: number | null;
  provider?: string | null;
}

export interface Situation {
  down?: number | null;
  distance?: number | null;
  yardLine?: number | null;
  downDistanceText?: string | null;
  possession?: string | null; // team id
  possessionTeam?: string | null;
  isRedZone: boolean;
  lastPlay?: string | null;
}

export interface TopPerformer {
  id: string | null;
  name: string;
  shortName: string | null;
  teamId: string | null;
  teamAbbr: string | null;
  position: string | null;
  headshot: string | null;
  category: string | null; // NFL: PASS / RUSH / REC
  line: string | null;
}

export interface TopPerformers {
  scope: 'game' | 'season';
  players: TopPerformer[];
}

export interface Game {
  id: string;
  name: string | null;
  shortName: string | null;
  homeTeam: Team | null;
  awayTeam: Team | null;
  status: GameStatus;
  isLive: boolean;
  startTime: string | null;
  odds?: GameLine | null;
  situation?: Situation | null;
  seasonType?: number | null;
  isClubGame?: boolean | null;
  topPerformers?: TopPerformers | null;
}

export interface GamesResponse {
  games: Game[];
  lastUpdated: string;
  week: number | null;
  season: number | null;
}

export interface InjuryEntry {
  name: string | null;
  position: string | null;
  status: string | null;
  type: string | null;
}

export interface LastFiveEntry {
  result: string | null;
  score: string | null;
  atVs: string | null;
  opponent: string | null;
}

export interface TeamStatEntry {
  label: string | null;
  value: string | null;
}

export interface SeasonSeriesSide {
  abbreviation: string | null;
  score: number | null;
  winner: boolean;
}

export interface SeasonSeries {
  summary: string | null;
  events: {
    id: string | null;
    date: string | null;
    status: string | null;
    home: SeasonSeriesSide | null;
    away: SeasonSeriesSide | null;
  }[];
}

// Drive / leaders / scoring plays are passed through from the backend as-is.
export type Drive = Record<string, any>;
export type StatLeader = Record<string, any>;
export type ScoringPlay = Record<string, any>;

export interface GameDetailData {
  id: string;
  name?: string | null;
  shortName?: string | null;
  startTime?: string | null;
  homeTeam: Team | null;
  awayTeam: Team | null;
  status: GameStatus;
  situation?: Situation | null;
  seasonType?: number | null;
  isClubGame?: boolean | null;
  currentDrive?: Drive | null;
  drives: Drive[];
  leaders: StatLeader[];
  scoringPlays: ScoringPlay[];
  lastUpdated: string;
  odds?: GameLine | null;
  lastPlay?: string | null;
  leadersLabel?: string | null;
  injuries?: { home: InjuryEntry[]; away: InjuryEntry[] } | null;
  lastFive?: { home: LastFiveEntry[]; away: LastFiveEntry[] } | null;
  seasonSeries?: SeasonSeries | null;
  teamStats?: { home: TeamStatEntry[]; away: TeamStatEntry[] } | null;
  venue?: string | null;
}

export interface BoxAthlete {
  id?: string | null;
  name: string | null;
  position: string | null;
  jersey: string | null;
  headshot: string | null;
  stats: Record<string, any>;
}

export interface BoxCategory {
  name: string | null;
  title: string | null;
  labels: string[];
  totals: Record<string, any>;
  athletes: BoxAthlete[];
}

export interface BoxScoreTeam {
  team: string | null;
  categories: BoxCategory[];
  teamStats: TeamStatEntry[];
}

export interface BoxScoreResponse {
  gameId: string;
  teams: BoxScoreTeam[];
  homeTeam: BoxScoreTeam;
  awayTeam: BoxScoreTeam;
  lastUpdated: string;
}

export interface Play {
  id: string | null;
  text: string | null;
  clock: string | null;
  period: number | null;
  team: string | null;
  scoringPlay: boolean;
  down?: number | null;
  distance?: number | null;
  yardLine?: number | null;
  yardsGained?: number | null;
  awayScore?: number | null;
  homeScore?: number | null;
}

export interface PlaysResponse {
  gameId: string;
  plays: Play[];
  total: number;
  limit: number;
  offset: number;
  lastUpdated: string;
}

export interface NewsItem {
  headline: string | null;
  description: string | null;
  published: string | null;
  link: string | null;
  image: string | null;
}

export interface NewsResponse {
  articles: NewsItem[];
  lastUpdated: string;
}

export interface PlayerGameLogEntry {
  gameId?: string | null;
  date?: string | null;
  opponent?: string | null;
  stats: any[];
}

export interface PlayerGameLogResponse {
  playerId?: string | null;
  player?: string | null;
  labels: string[];
  games: PlayerGameLogEntry[];
  lastUpdated: string;
}

export interface PlayerRosterEntry {
  id: string;
  name: string;
  position?: string | null;
  teamId?: string | null;
  teamAbbr?: string | null;
  teamName?: string | null;
  headshot?: string | null;
}

export interface GamePlayersResponse {
  gameId: string;
  sport: string;
  homeTeam: Team | null;
  awayTeam: Team | null;
  players: PlayerRosterEntry[];
}

export interface GameOdds {
  game_id: string;
  sport: string;
  home_ml_odds?: number | null;
  away_ml_odds?: number | null;
  home_ml_prob?: number | null;
  away_ml_prob?: number | null;
  spread?: number | null;
  spread_odds?: number | null;
  spread_away_odds?: number | null;
  total?: number | null;
  over_odds?: number | null;
  under_odds?: number | null;
  source?: string | null;
  fetched_at?: string | null;
}

export interface LiveOdds {
  game_id: string;
  sport: string;
  status: 'available' | 'not_offered' | 'closed' | 'failed';
  provider: string | null;
  fetched_at: string | null;
  odds_source: string | null;
  home_ml_odds?: number | null;
  away_ml_odds?: number | null;
  spread?: number | null;
  spread_home_odds?: number | null;
  spread_away_odds?: number | null;
  total?: number | null;
  over_odds?: number | null;
  under_odds?: number | null;
  markets_off: string[];
}

export interface PlayerProp {
  id: number;
  game_id: string;
  sport: string;
  player_id: string;
  player_name: string;
  player_espn_id?: string | null;
  team: string;
  stat_type: string;
  line: number;
  price?: number | null;
  source?: string | null;
  fetched_at?: string | null;
  sgp_supported?: boolean;
}

// Games API
export const gamesAPI = {
  getAll: async (): Promise<GamesResponse> => {
    const response = await api.get<GamesResponse>('/games');
    return response.data;
  },

  getLive: async (): Promise<GamesResponse> => {
    const response = await api.get<GamesResponse>('/games/live');
    return response.data;
  },

  getDetail: async (gameId: string) => {
    const response = await api.get(`/games/${gameId}`);
    return response.data;
  },

  getPlays: async (gameId: string, limit = 50, offset = 0): Promise<PlaysResponse> => {
    const response = await api.get<PlaysResponse>(`/games/${gameId}/plays`, {
      params: { limit, offset },
    });
    return response.data;
  },

  getBoxScore: async (gameId: string) => {
    const response = await api.get(`/games/${gameId}/boxscore`);
    return response.data;
  },

  getNews: async (gameId: string) => {
    const response = await api.get(`/games/${gameId}/news`);
    return response.data;
  },

  getPlayers: async (gameId: string): Promise<GamePlayersResponse> => {
    const response = await api.get<GamePlayersResponse>(`/games/${gameId}/players`);
    return response.data;
  },
};

// NBA Games API
export const nbaGamesAPI = {
  getAll: async (): Promise<GamesResponse> => {
    const response = await api.get<GamesResponse>('/nba/games');
    return response.data;
  },

  getLive: async (): Promise<GamesResponse> => {
    const response = await api.get<GamesResponse>('/nba/games/live');
    return response.data;
  },

  getDetail: async (gameId: string) => {
    const response = await api.get(`/nba/games/${gameId}`);
    return response.data;
  },

  getPlays: async (gameId: string, limit = 50, offset = 0): Promise<PlaysResponse> => {
    const response = await api.get<PlaysResponse>(`/nba/games/${gameId}/plays`, {
      params: { limit, offset },
    });
    return response.data;
  },

  getBoxScore: async (gameId: string) => {
    const response = await api.get(`/nba/games/${gameId}/boxscore`);
    return response.data;
  },

  getNews: async (gameId: string) => {
    const response = await api.get(`/nba/games/${gameId}/news`);
    return response.data;
  },

  getPlayers: async (gameId: string): Promise<GamePlayersResponse> => {
    const response = await api.get<GamePlayersResponse>(`/nba/games/${gameId}/players`);
    return response.data;
  },
};

// Odds API
export const oddsAPI = {
  getGameOdds: async (gameId: string): Promise<GameOdds> => {
    const response = await api.get<GameOdds>(`/games/${gameId}/odds`);
    return response.data;
  },
  refreshGameOdds: async (gameId: string): Promise<GameOdds> => {
    const response = await api.post<GameOdds>(`/games/${gameId}/odds/refresh`);
    return response.data;
  },
  getNbaGameOdds: async (gameId: string): Promise<GameOdds> => {
    const response = await api.get<GameOdds>(`/nba/games/${gameId}/odds`);
    return response.data;
  },
  refreshNbaGameOdds: async (gameId: string): Promise<GameOdds> => {
    const response = await api.post<GameOdds>(`/nba/games/${gameId}/odds/refresh`);
    return response.data;
  },
  refreshOdds: async (sport: SportId, gameId: string): Promise<GameOdds> => {
    const response = await api.post<GameOdds>(apiPath(sport, `/games/${gameId}/odds/refresh`));
    return response.data;
  },
};

// Bankroll API
export interface Bankroll {
  sport: string;
  week: number;
  season: number;
  weekly_allotment: number;
  running_balance: number;
  current_balance: number;
  picks_made: number;
  min_picks_per_week: number;
  picks_remaining: number;
}

export const bankrollAPI = {
  // Single shared bankroll across sports
  get: async (): Promise<Bankroll> => {
    const response = await api.get<Bankroll>('/bankroll');
    return response.data;
  },
};

// Player Props API
export const propsAPI = {
  getAllProps: async (): Promise<PlayerProp[]> => {
    const response = await api.get<PlayerProp[]>('/props');
    return response.data;
  },
  getAllNbaProps: async (): Promise<PlayerProp[]> => {
    const response = await api.get<PlayerProp[]>('/nba/props');
    return response.data;
  },
  getGameProps: async (gameId: string): Promise<PlayerProp[]> => {
    const response = await api.get<PlayerProp[]>(`/games/${gameId}/props`);
    return response.data;
  },
  getNbaGameProps: async (gameId: string): Promise<PlayerProp[]> => {
    const response = await api.get<PlayerProp[]>(`/nba/games/${gameId}/props`);
    return response.data;
  },
  refreshAllProps: async (): Promise<PlayerProp[]> => {
    const response = await api.post<PlayerProp[]>('/props/refresh');
    return response.data;
  },
  refreshAllNbaProps: async (): Promise<PlayerProp[]> => {
    const response = await api.post<PlayerProp[]>('/nba/props/refresh');
    return response.data;
  },
  refreshGameProps: async (gameId: string): Promise<PlayerProp[]> => {
    const response = await api.post<PlayerProp[]>(`/games/${gameId}/props/refresh`);
    return response.data;
  },
  refreshNbaGameProps: async (gameId: string): Promise<PlayerProp[]> => {
    const response = await api.post<PlayerProp[]>(`/nba/games/${gameId}/props/refresh`);
    return response.data;
  },
  refreshProps: async (sport: SportId, gameId?: string): Promise<PlayerProp[]> => {
    const path = gameId ? `/games/${gameId}/props/refresh` : '/props/refresh';
    const response = await api.post<PlayerProp[]>(apiPath(sport, path));
    return response.data;
  },
};

// ---- Player pages (Phase 5.1) ----
export type PlayerSport = 'nfl' | 'nba' | 'mlb';
export type StatBlock = Record<string, number | null>;

export interface PlayerStatus {
  injury_status: string | null;
  injury_detail: string | null;
  expected_return: string | null;
  roster_status: string | null;
}

export interface PlayerSeasonOption {
  season: number;
  label: string;
}

export interface PlayerStatStrip {
  season: number;
  games: number;
  averages: StatBlock;
  totals: StatBlock;
  derived: StatBlock;
}

export interface PlayerProfile {
  espn_id: string;
  sport: PlayerSport;
  name: string;
  first_name: string | null;
  last_name: string | null;
  position_abbr: string | null;
  position_name: string | null;
  jersey: string | null;
  headshot_url: string | null;
  current_team_id: string | null;
  current_team_abbr: string | null;
  experience_years: number | null;
  status: PlayerStatus | null;
  seasons_available: PlayerSeasonOption[];
  default_season: number | null;
  season_label: string | null;
  fallback: boolean;
  incomplete_seasons: number[];
  stat_strip: PlayerStatStrip | null;
}

export interface PlayerGameLogRow {
  game_espn_id: string;
  date: string;
  season: number;
  season_type: number;
  week: number | null;
  opponent_abbr: string | null;
  opponent_team_id: string | null;
  home_away: string | null;
  did_not_play: boolean;
  starter: boolean | null;
  result: 'W' | 'L' | 'T' | null;
  team_score: number | null;
  opponent_score: number | null;
  [stat: string]: any;
}

export interface PlayerSeasonRow {
  season: number;
  season_label: string;
  games_played: number;
  averages: StatBlock;
  totals: StatBlock;
  derived: StatBlock;
}

export interface SplitBucket {
  label: string;
  games: number;
  averages: StatBlock;
  totals: StatBlock;
  derived: StatBlock;
}

export interface PlayerSplits {
  season: number | null;
  scope: 'season' | 'career';
  overall: SplitBucket;
  last_5: SplitBucket;
  last_10: SplitBucket;
  home: SplitBucket;
  away: SplitBucket;
  preseason: SplitBucket;
  regular: SplitBucket;
  playoffs: SplitBucket;
}

export interface PlayerVsOpponent {
  opponent_team_id: string;
  season: number | null;
  games: number;
  averages: StatBlock;
  totals: StatBlock;
  derived: StatBlock;
  game_log: PlayerGameLogRow[];
  available_opponents: { team_id: string; abbr: string }[];
}

export interface OverviewHigh {
  value: number;
  season: number | null;
  game_id: string;
  date: string | null;
  opp_abbr: string | null;
}

export interface OverviewTrendPoint {
  game_id: string;
  date: string | null;
  opp_abbr: string | null;
  value: number | null;
}

export interface PlayerOverview {
  espn_id: string;
  sport: PlayerSport;
  default_season: number | null;
  season_label: string | null;
  keys: string[];
  bio: {
    age: number | null;
    birth_date: string | null;
    height_in: number | null;
    weight_lb: number | null;
    height_display: string | null;
    college: string | null;
    draft: { year: number | null; round: number | null; pick: number | null } | null;
    years_pro: number | null;
    birth_place: string | null;
  };
  trends: {
    season: number | null;
    stats: { key: string; season_avg: number | null; points: OverviewTrendPoint[] }[];
  };
  highs: { career: Record<string, OverviewHigh | null>; season: Record<string, OverviewHigh | null> };
  comparison: { key: string; season_avg: number | null; career_avg: number | null }[];
  injury: PlayerStatus | null;
  last_5: PlayerGameLogRow[];
  splits: { last_5: SplitBucket; last_10: SplitBucket; home: SplitBucket; away: SplitBucket } | null;
  available_opponents: { team_id: string; abbr: string }[];
}

export interface PlayerSearchHit {
  espn_id: string;
  sport: PlayerSport;
  name: string;
  position_abbr: string | null;
  current_team_abbr: string | null;
  headshot_url: string | null;
}

export interface TeamVsSide {
  team_id: string;
  team_abbr: string;
  points: number | null;
  [col: string]: any;
}

export interface TeamVsTeam {
  team_id: string;
  opponent_team_id: string;
  season: number | null;
  games: {
    game_espn_id: string;
    date: string;
    season: number;
    season_type: number;
    week: number | null;
    home_away: string | null;
    result: 'W' | 'L' | 'T' | null;
    team: TeamVsSide;
    opponent: TeamVsSide;
  }[];
  averages: { team: Record<string, any>; opponent: Record<string, any> };
}

// Player API
export const playersAPI = {
  search: async (q: string, sport?: PlayerSport, limit = 10): Promise<PlayerSearchHit[]> =>
    (await api.get<PlayerSearchHit[]>('/players/search', { params: { q, sport, limit } })).data,
  profile: async (sport: PlayerSport, espnId: string): Promise<PlayerProfile> =>
    (await api.get<PlayerProfile>(`/players/${sport}/${espnId}`)).data,
  news: async (sport: PlayerSport, espnId: string): Promise<NewsResponse> =>
    (await api.get<NewsResponse>(`/players/${sport}/${espnId}/news`)).data,
  overview: async (sport: PlayerSport, espnId: string): Promise<PlayerOverview> =>
    (await api.get<PlayerOverview>(`/players/${sport}/${espnId}/overview`)).data,
  gameLog: async (
    sport: PlayerSport,
    espnId: string,
    season: number,
    seasonType?: number,
  ): Promise<PlayerGameLogRow[]> =>
    (
      await api.get<PlayerGameLogRow[]>(`/players/${sport}/${espnId}/gamelog`, {
        params: { season, season_type: seasonType },
      })
    ).data,
  seasons: async (sport: PlayerSport, espnId: string): Promise<PlayerSeasonRow[]> =>
    (await api.get<PlayerSeasonRow[]>(`/players/${sport}/${espnId}/seasons`)).data,
  splits: async (sport: PlayerSport, espnId: string, season?: number): Promise<PlayerSplits> =>
    (await api.get<PlayerSplits>(`/players/${sport}/${espnId}/splits`, { params: { season } })).data,
  vsOpponent: async (
    sport: PlayerSport,
    espnId: string,
    opponentTeamId: string,
    season?: number,
  ): Promise<PlayerVsOpponent> =>
    (
      await api.get<PlayerVsOpponent>(`/players/${sport}/${espnId}/vs/${opponentTeamId}`, {
        params: { season },
      })
    ).data,

  getGamelog: async (playerId: string, limit = 10): Promise<PlayerGameLogResponse> => {
    const response = await api.get<PlayerGameLogResponse>(`/players/${playerId}/gamelog`, {
      params: { limit },
    });
    return response.data;
  },
  getNbaGamelog: async (playerId: string, limit = 10): Promise<PlayerGameLogResponse> => {
    const response = await api.get<PlayerGameLogResponse>(`/nba/players/${playerId}/gamelog`, {
      params: { limit },
    });
    return response.data;
  },
};

export interface MatchupPlayer {
  espn_id: string;
  name: string | null;
  position: string | null;
  jersey: string | null;
  headshot_url: string | null;
  team_id: string | null;
  team_abbr: string | null;
  strip_key: string;
  games: number;
  season_avg: Record<string, number | null>;
  rank_key: string | null;
  rank_value: number | null;
  vs_opp: { games: number; avg: Record<string, number | null> };
  injury_status: string | null;
}

export interface GameMatchups {
  season: number | null;
  sport: string;
  home: { team_id: string; top_players: MatchupPlayer[] };
  away: { team_id: string; top_players: MatchupPlayer[] };
  matchups: { group: string; home: MatchupPlayer | null; away: MatchupPlayer | null }[];
}

export interface TeamGame {
  game_id: string;
  start_time: string;
  opponent_id: string;
  opponent_label: string;
  is_home: boolean;
  team_score: number | null;
  opponent_score: number | null;
  result: 'W' | 'L' | 'T' | null;
}

export interface TeamGames {
  sport: string;
  season: number;
  current_season: number;
  team: {
    id: string;
    abbr: string;
    name: string;
    logo: string | null;
    logo_dark: string | null;
    color: string | null;
    alternate_color: string | null;
  };
  upcoming: TeamGame[];
  completed: TeamGame[];
  upcoming_status: 'ok' | 'degraded' | 'unavailable';
}

export const teamsAPI = {
  games: async (sport: 'nfl' | 'nba', teamId: string, season?: number): Promise<TeamGames> =>
    (await api.get<TeamGames>(`/teams/${sport}/${teamId}/games`, { params: { season } })).data,
  matchupPlayers: async (sport: PlayerSport, homeId: string, awayId: string): Promise<GameMatchups> =>
    (await api.get<GameMatchups>(`/teams/${sport}/${homeId}/matchup/${awayId}/players`)).data,
  vsTeam: async (
    sport: PlayerSport,
    teamId: string,
    opponentTeamId: string,
    season?: number,
    limit = 20,
  ): Promise<TeamVsTeam> =>
    (
      await api.get<TeamVsTeam>(`/teams/${sport}/${teamId}/vs/${opponentTeamId}`, {
        params: { season, limit },
      })
    ).data,
};

// News API
export const newsAPI = {
  getAll: async (team?: string): Promise<NewsResponse> => {
    const response = await api.get<NewsResponse>('/news', {
      params: team ? { team } : {},
    });
    return response.data;
  },
  getAllNba: async (team?: string): Promise<NewsResponse> => {
    const response = await api.get<NewsResponse>('/nba/news', {
      params: team ? { team } : {},
    });
    return response.data;
  },
  getAllMlb: async (team?: string): Promise<NewsResponse> => {
    const response = await api.get<NewsResponse>('/mlb/news', {
      params: team ? { team } : {},
    });
    return response.data;
  },
};

// Auth API
export const authAPI = {
  getProviders: async () => {
    const response = await api.get('/auth/providers');
    return response.data;
  },
  getMe: async () => {
    const response = await api.get('/auth/me');
    return response.data;
  },
  logout: async () => {
    const response = await api.post('/auth/logout');
    return response.data;
  },
  updateMe: async (display_name: string) => {
    const response = await api.patch('/auth/me', { display_name });
    return response.data;
  },
};

// Advice API
export interface AdviceResponse {
  advice: string;
  cached: boolean;
  pick: string;
  prediction_type: string;
  odds?: string | null;
  to_win?: number | null;
  data_status?: {
    last_updated?: string | null;
    stale: boolean;
    missing_fields: string[];
  };
}

export type OddsPayload = {
  home_ml_odds?: number | null;
  away_ml_odds?: number | null;
  spread?: number | null;
  spread_odds?: number | null;
  total?: number | null;
  over_odds?: number | null;
  under_odds?: number | null;
};

export const adviceAPI = {
  getNflAdvice: async (
    gameId: string,
    prediction_type: string,
    pick: string,
    wager_amount: number,
    odds?: OddsPayload | null,
  ): Promise<AdviceResponse> => {
    const response = await api.post<AdviceResponse>(`/games/${gameId}/advice`, {
      prediction_type,
      pick,
      wager_amount,
      ...(odds ? { odds } : {}),
    });
    return response.data;
  },

  getNbaAdvice: async (
    gameId: string,
    prediction_type: string,
    pick: string,
    wager_amount: number,
    odds?: OddsPayload | null,
  ): Promise<AdviceResponse> => {
    const response = await api.post<AdviceResponse>(`/nba/games/${gameId}/advice`, {
      prediction_type,
      pick,
      wager_amount,
      ...(odds ? { odds } : {}),
    });
    return response.data;
  },
};

// Health check
export const healthAPI = {
  check: async () => {
    const response = await api.get('/health');
    return response.data;
  },
};

// Named export for convenience
export const apiClient = api;

export default api;
