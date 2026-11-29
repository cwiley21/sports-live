import { useQuery, keepPreviousData } from '@tanstack/react-query';
import { nflAnalyticsAPI, type PassRushParams } from '../api/nflAnalytics';

const STALE = 5 * 60 * 1000;

const paramsKey = (p: PassRushParams, withSide: boolean) => ({
  season: p.season ?? null,
  seasonType: p.seasonType ?? 'REG',
  ...(withSide ? { side: p.side ?? 'defense' } : {}),
});

export const useTeamPassRush = (teamId: string | undefined, params: PassRushParams = {}) =>
  useQuery({
    queryKey: ['nfl-analytics', 'pass-rush', 'team', teamId, paramsKey(params, true)],
    queryFn: () => nflAnalyticsAPI.teamPassRush(teamId!, params),
    enabled: !!teamId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

export const usePlayerPassRush = (espnId: string | undefined, params: PassRushParams = {}) =>
  useQuery({
    queryKey: ['nfl-analytics', 'pass-rush', 'player', espnId, paramsKey(params, false)],
    queryFn: () => nflAnalyticsAPI.playerPassRush(espnId!, params),
    enabled: !!espnId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });
