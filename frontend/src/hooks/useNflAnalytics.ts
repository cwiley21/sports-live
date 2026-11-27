import { useMutation, useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import {
  nflAnalyticsAPI,
  type PinScope,
  type QueryParams,
  type WindowId,
} from '../api/nflAnalytics';
import { useAppStore } from '../store/appStore';

const STALE = 5 * 60 * 1000;

export const PIN_ERROR_MESSAGE = 'Could not save your pins. Check your connection and try again.';

const paramsKey = (p: QueryParams) => ({
  season: p.season ?? null,
  seasonType: p.seasonType ?? 'REG',
  window: p.window ?? 'season',
});

export const usePlayerAdvanced = (
  sport: string,
  espnId: string | undefined,
  params: QueryParams = {},
) =>
  useQuery({
    queryKey: ['nfl-analytics', 'player', espnId, paramsKey(params)],
    queryFn: () => nflAnalyticsAPI.playerAdvanced(espnId!, params),
    enabled: sport === 'nfl' && !!espnId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

export const useTeamAnalytics = (
  sport: string,
  teamId: string | undefined,
  params: QueryParams = {},
) =>
  useQuery({
    queryKey: ['nfl-analytics', 'team', teamId, paramsKey(params)],
    queryFn: () => nflAnalyticsAPI.team(teamId!, params),
    enabled: sport === 'nfl' && !!teamId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

export const useOutlook = (sport: string, gameId: string | undefined, window: WindowId = 'season') =>
  useQuery({
    queryKey: ['nfl-analytics', 'outlook', gameId, { window }],
    queryFn: () => nflAnalyticsAPI.outlook(gameId!, window),
    enabled: sport === 'nfl' && !!gameId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

/** Published models for one game. `enabled` holds the request back until the Analytics tab is opened. */
export const useGameModels = (sport: string, gameId: string | undefined, enabled = true) =>
  useQuery({
    queryKey: ['nfl-analytics', 'models', gameId],
    queryFn: () => nflAnalyticsAPI.models(gameId!),
    enabled: enabled && sport === 'nfl' && !!gameId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

/** One NFL week's slate. Previews refresh no faster than once a minute. */
export const useSlate = (season: number | null, week: number | null) =>
  useQuery({
    queryKey: ['nfl-analytics', 'slate', season, week],
    queryFn: () => nflAnalyticsAPI.getSlate(season!, week!),
    enabled: season != null && week != null,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    refetchInterval: 60_000,
    retry: false,
  });

/** Seasons and weeks that have games, plus the current week (server decides it). */
export const useScheduleWeeks = () =>
  useQuery({
    queryKey: ['nfl-analytics', 'schedule', 'weeks'],
    queryFn: () => nflAnalyticsAPI.scheduleWeeks(),
    staleTime: STALE,
    retry: false,
  });

/** The games of one season + week. */
export const useWeekGames = (season: number | null, week: number | null) =>
  useQuery({
    queryKey: ['nfl-analytics', 'schedule', 'games', season, week],
    queryFn: () => nflAnalyticsAPI.weekGames(season!, week!),
    enabled: season != null && week != null,
    staleTime: STALE,
    retry: false,
  });

/** Season and week of one ESPN game, for deep links that carry only `?game=`. */
export const useGameLookup = (espnId: string | null, enabled: boolean) =>
  useQuery({
    queryKey: ['nfl-analytics', 'schedule', 'lookup', espnId],
    queryFn: () => nflAnalyticsAPI.lookupGame(espnId!),
    enabled: enabled && !!espnId,
    staleTime: STALE,
    retry: false,
  });

const pinsKey = (scope: PinScope) => ['nfl-analytics', 'pins', scope] as const;

export const usePins = (scope: PinScope) => {
  const authed = useAppStore((s) => s.authStatus === 'authenticated');
  return useQuery({
    queryKey: pinsKey(scope),
    queryFn: () => nflAnalyticsAPI.getPins(scope),
    enabled: authed,
    staleTime: STALE,
    retry: false,
  });
};

const pinsWriteKey = (scope: PinScope) => ['nfl-analytics', 'pins-write', scope] as const;

/**
 * Optimistic pin replace-all. `error` is set on failure; show PIN_ERROR_MESSAGE.
 *
 * Writes for one scope run one at a time in click order (mutation scope), so the server always
 * ends with the latest list. The cache is updated optimistically on every click; only the last
 * pending write applies the server's answer, and a failure refetches the server's pins instead
 * of restoring a snapshot that a later click has already replaced.
 */
export const useSetPins = (scope: PinScope) => {
  const qc = useQueryClient();
  const isLastWrite = () => qc.isMutating({ mutationKey: pinsWriteKey(scope) }) <= 1;
  return useMutation({
    mutationKey: pinsWriteKey(scope),
    scope: { id: `nfl-analytics-pins-${scope}` },
    mutationFn: (keys: string[]) => nflAnalyticsAPI.putPins(scope, keys),
    onMutate: async (keys) => {
      await qc.cancelQueries({ queryKey: pinsKey(scope) });
      qc.setQueryData<string[]>(pinsKey(scope), keys);
    },
    onSuccess: (saved) => {
      if (isLastWrite()) qc.setQueryData<string[]>(pinsKey(scope), saved);
      void qc.invalidateQueries({ queryKey: ['nfl-analytics', scope === 'player' ? 'player' : 'team'] });
      if (scope === 'team') void qc.invalidateQueries({ queryKey: ['nfl-analytics', 'outlook'] });
    },
    onError: () => {
      if (isLastWrite()) void qc.invalidateQueries({ queryKey: pinsKey(scope) });
    },
  });
};

/** The 32 NFL teams for search. Static data: fetched once per session. */
export function useNflTeams(enabled = true) {
  return useQuery({
    queryKey: ['nfl-analytics', 'teams'],
    queryFn: () => nflAnalyticsAPI.teams(),
    enabled,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  });
}

/** League view: all teams for the window. Previous data stays visible while a new window loads. */
export function useNflLeague(window: 'season' | 'l5') {
  return useQuery({
    queryKey: ['nfl-analytics', 'league', window],
    queryFn: () => nflAnalyticsAPI.league({ window }),
    staleTime: STALE,
    retry: false,
    placeholderData: keepPreviousData,
  });
}
