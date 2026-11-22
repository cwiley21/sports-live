import { api } from './client';
import type { GameModelsResponse } from './nflAnalytics';

// Public NBA schedule and model routes (plan 15.1-05). Always through the shared axios client.
const BASE = '/analytics/nba';

export type NbaGameStatus = 'final' | 'live' | 'scheduled' | 'postponed';

export interface NbaSeasonRow {
  season: number;
  first_date: string;
  last_date: string;
  n_games: number;
}

export interface NbaSeasons {
  current: { season: number; date: string } | null;
  seasons: NbaSeasonRow[];
}

export interface NbaSlateGame {
  espn_id: string;
  season: number;
  tip_off_utc: string | null;
  home: string | null;
  away: string | null;
  home_id: string | null;
  away_id: string | null;
  home_score: number | null;
  away_score: number | null;
  status: NbaGameStatus;
  model_eligible: boolean;
}

export interface NbaSlate {
  date: string;
  games: NbaSlateGame[];
}

export interface NbaLookup {
  espn_id: string;
  season: number;
  date: string;
  status: NbaGameStatus;
}

export const nbaPublicAPI = {
  seasons: () => api.get<NbaSeasons>(`${BASE}/schedule/seasons`).then((r) => r.data),
  slate: (date: string) =>
    api.get<NbaSlate>(`${BASE}/schedule/slate`, { params: { date } }).then((r) => r.data),
  lookup: (espnId: string) =>
    api.get<NbaLookup>(`${BASE}/schedule/lookup`, { params: { espn_id: espnId } }).then((r) => r.data),
  models: (espnId: string) =>
    api.get<GameModelsResponse>(`${BASE}/games/${encodeURIComponent(espnId)}/models`).then((r) => r.data),
};
