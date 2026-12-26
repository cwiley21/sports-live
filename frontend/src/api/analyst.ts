import { apiClient } from './client';
import type { SportId } from '../config/sports';

export type ConfidenceLevel = 'high' | 'medium' | 'low';
export type PropDirection = 'OVER' | 'UNDER' | 'PASS';

export interface AnalystDataStatus {
  last_updated?: string | null;
  missing_fields?: string[];
}

export interface GameAnalysis {
  sport: string;
  game_id: string;
  lean_side: string;
  spread_view: string;
  total_view: string;
  confidence: ConfidenceLevel;
  key_edges: string[];
  risk_flags: string[];
  summary: string;
  data_status: AnalystDataStatus;
  provider: string;
  cached: boolean;
  context_hash: string;
}

export interface PropPickAnalysis {
  prop_id: number;
  player_name: string;
  team?: string | null;
  stat_type: string;
  line: number;
  direction: PropDirection;
  confidence: ConfidenceLevel;
  rationale: string;
}

export interface PropsAnalysis {
  sport: string;
  game_id: string;
  picks: PropPickAnalysis[];
  summary: string;
  data_status: AnalystDataStatus;
  provider: string;
  cached: boolean;
  context_hash: string;
}

export interface AskAnalysis {
  sport: string;
  game_id: string;
  question: string;
  answer: string;
  cited_prop_ids: number[];
  cited_metrics: string[];
  confidence: ConfidenceLevel;
  data_status: AnalystDataStatus;
  provider: string;
  cached: boolean;
  context_hash: string;
}

export interface CachedAnalystResponse {
  sport: string;
  game_id: string;
  available: boolean;
  game: GameAnalysis | null;
  props: PropsAnalysis | null;
  data_status: AnalystDataStatus;
  context_hash: string;
}

export const analystAPI = {
  getCached: async (sport: SportId, gameId: string): Promise<CachedAnalystResponse> => {
    const { data } = await apiClient.get<CachedAnalystResponse>(
      `/analyst/games/${encodeURIComponent(sport)}/${encodeURIComponent(gameId)}/cached`,
    );
    return data;
  },

  analyzeGame: async (sport: SportId, gameId: string): Promise<GameAnalysis> => {
    const { data } = await apiClient.post<GameAnalysis>(
      `/analyst/games/${encodeURIComponent(sport)}/${encodeURIComponent(gameId)}`,
    );
    return data;
  },

  analyzeProps: async (sport: SportId, gameId: string, playerPropId?: number): Promise<PropsAnalysis> => {
    const { data } = await apiClient.post<PropsAnalysis>(
      `/analyst/props/${encodeURIComponent(sport)}/${encodeURIComponent(gameId)}`,
      playerPropId != null ? { player_prop_id: playerPropId } : {},
    );
    return data;
  },

  ask: async (sport: SportId, gameId: string, question: string, propId?: number): Promise<AskAnalysis> => {
    const { data } = await apiClient.post<AskAnalysis>('/analyst/ask', {
      sport,
      game_id: gameId,
      question,
      ...(propId != null ? { prop_id: propId } : {}),
    });
    return data;
  },
};
