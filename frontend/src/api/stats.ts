import { apiClient } from './client';

export interface WeeklyPoint {
  season: number;
  week: number;
  week_start: string;
  balance: number;
}

export interface BetTypeStat {
  type: 'moneyline' | 'spread' | 'over_under' | 'sgp_power' | 'sgp_flex' | 'parlay';
  wins: number;
  losses: number;
  net_points: number;
}

export interface RecentPickStat {
  id: number;
  sport: string;
  type: string;
  game_name: string;
  pick: string;
  won: boolean;
  stake: number;
  net_points: number;
  settled_at?: string | null;
}

export interface MyStats {
  current_balance: number;
  weekly_allotment: number;
  week: number;
  season: number;
  weekly: WeeklyPoint[];
  by_type: BetTypeStat[];
  wins?: number;
  losses?: number;
  win_rate?: number | null;
  total_staked?: number;
  total_net?: number;
  roi_pct?: number | null;
  recent_picks?: RecentPickStat[];
}

export const statsAPI = {
  getMyStats: async (): Promise<MyStats> => {
    const response = await apiClient.get<MyStats>('/my-stats');
    return response.data;
  },
};
