import { useEffect, useRef } from 'react';
import { useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import { nflAnalyticsAPI, type PassRushParams, type FieldViewParams, type CoverageParams } from '../api/nflAnalytics';
import { DETAIL_POLL_MS } from './useGamesQuery';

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

const coverageKey = (p: CoverageParams, withSide: boolean) => ({
  season: p.season ?? null,
  seasonType: p.seasonType ?? 'REG',
  ...(withSide ? { side: p.side ?? 'defense' } : {}),
});

/** Components must read `q.isPlaceholderData ? undefined : q.data` (keepPreviousData). */
export const useTeamCoverageRush = (teamId: string | undefined, params: CoverageParams = {}) =>
  useQuery({
    queryKey: ['nfl-analytics', 'coverage-pass-rush', 'team', teamId, coverageKey(params, true)],
    queryFn: () => nflAnalyticsAPI.teamCoveragePassRush(teamId!, params),
    enabled: !!teamId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

export const usePlayerCoverageRush = (espnId: string | undefined, params: CoverageParams = {}) =>
  useQuery({
    queryKey: ['nfl-analytics', 'coverage-pass-rush', 'player', espnId, coverageKey(params, false)],
    queryFn: () => nflAnalyticsAPI.playerCoveragePassRush(espnId!, params),
    enabled: !!espnId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

const fvKey = (p: FieldViewParams, extra: 'side' | 'role' | 'none') => ({
  season: p.season ?? null,
  seasonType: p.seasonType ?? 'REG',
  ...(extra === 'side' ? { side: p.side ?? 'offense' } : {}),
  ...(extra === 'role' ? { role: p.role ?? 'passer' } : {}),
});

export const useTeamThrowZones = (teamId: string | undefined, params: FieldViewParams = {}) =>
  useQuery({
    queryKey: ['nfl-analytics', 'throw-zones', 'team', teamId, fvKey(params, 'side')],
    queryFn: () => nflAnalyticsAPI.throwZonesTeam(teamId!, params),
    enabled: !!teamId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

export const usePlayerThrowZones = (espnId: string | undefined, params: FieldViewParams = {}) =>
  useQuery({
    queryKey: ['nfl-analytics', 'throw-zones', 'player', espnId, fvKey(params, 'role')],
    queryFn: () => nflAnalyticsAPI.throwZonesPlayer(espnId!, params),
    enabled: !!espnId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

export const useTeamRunGaps = (teamId: string | undefined, params: FieldViewParams = {}) =>
  useQuery({
    queryKey: ['nfl-analytics', 'run-gaps', 'team', teamId, fvKey(params, 'side')],
    queryFn: () => nflAnalyticsAPI.runGapsTeam(teamId!, params),
    enabled: !!teamId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

export const usePlayerRunGaps = (espnId: string | undefined, params: FieldViewParams = {}) =>
  useQuery({
    queryKey: ['nfl-analytics', 'run-gaps', 'player', espnId, fvKey(params, 'none')],
    queryFn: () => nflAnalyticsAPI.runGapsPlayer(espnId!, params),
    enabled: !!espnId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

export const usePlayerRoutes = (espnId: string | undefined, params: FieldViewParams = {}) =>
  useQuery({
    queryKey: ['nfl-analytics', 'routes', 'player', espnId, fvKey(params, 'none')],
    queryFn: () => nflAnalyticsAPI.routesPlayer(espnId!, params),
    enabled: !!espnId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

/**
 * Polls only while the game is live (never for pre or post games). No timers. While live the data
 * is always stale; when the game leaves the live state the cached chart is refetched once, so the
 * final drive is never missed behind the 5 minute stale window.
 */
export const useGameDrives = (gameId: string | undefined, isLive: boolean) => {
  const qc = useQueryClient();
  const wasLive = useRef(isLive);
  useEffect(() => {
    if (wasLive.current && !isLive && gameId) {
      void qc.invalidateQueries({ queryKey: ['nfl-analytics', 'drives', gameId] });
    }
    wasLive.current = isLive;
  }, [isLive, gameId, qc]);
  return useQuery({
    queryKey: ['nfl-analytics', 'drives', gameId],
    queryFn: () => nflAnalyticsAPI.gameDrives(gameId!),
    enabled: !!gameId,
    placeholderData: keepPreviousData,
    staleTime: isLive ? 0 : STALE,
    retry: false,
    refetchInterval: isLive ? DETAIL_POLL_MS : false,
  });
};
