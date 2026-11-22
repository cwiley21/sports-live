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

export interface MyStats {
  current_balance: number;
  weekly_allotment: number;
  week: number;
  season: number;
  weekly: WeeklyPoint[];
  by_type: BetTypeStat[];
}

export const statsAPI = {
  getMyStats: async (): Promise<MyStats> => {
    const response = await apiClient.get<MyStats>('/my-stats');
    return response.data;
  },
};
