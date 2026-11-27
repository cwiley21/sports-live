import { useMutation, useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import { nbaAnalyticsAPI, type PinScope, type QueryParams } from '../api/nbaAnalytics';
import { useAppStore } from '../store/appStore';

// NBA hooks. Same structure as the NFL hooks but a separate root query key ('nba-analytics'), so an
// NBA pin write can never invalidate or overwrite NFL cache entries (T-14-64).

const STALE = 5 * 60 * 1000;

// Duplicated on purpose: the NBA module does not import from the NFL hook module.
export const PIN_ERROR_MESSAGE = 'Could not save your pins. Check your connection and try again.';

const paramsKey = (p: QueryParams) => ({
  season: p.season ?? null,
  seasonType: p.seasonType ?? 'REG',
  window: p.window ?? 'season',
});

export const useNbaPlayerAdvanced = (
  sport: string,
  espnId: string | undefined,
  params: QueryParams = {},
) =>
  useQuery({
    queryKey: ['nba-analytics', 'player', espnId, paramsKey(params)],
    queryFn: () => nbaAnalyticsAPI.playerAdvanced(espnId!, params),
    enabled: sport === 'nba' && !!espnId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

export const useNbaTeam = (sport: string, teamId: string | undefined, params: QueryParams = {}) =>
  useQuery({
    queryKey: ['nba-analytics', 'team', teamId, paramsKey(params)],
    queryFn: () => nbaAnalyticsAPI.team(teamId!, params),
    enabled: sport === 'nba' && !!teamId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

/** Opponent-adjusted pregame matchup. The key carries the game id so one game never shows another's data. */
export const useNbaOutlook = (sport: string, gameId: string | undefined) =>
  useQuery({
    queryKey: ['nba-analytics', 'outlook', gameId],
    queryFn: () => nbaAnalyticsAPI.outlook(gameId!),
    enabled: sport === 'nba' && !!gameId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

/**
 * Makes-and-misses points. Lazy: pass `enabled` = true only once the Makes and misses view has been
 * selected, so the (up to 2,500 point) payload is never fetched for the zone view.
 */
export const useNbaShots = (
  sport: string,
  espnId: string | undefined,
  params: Pick<QueryParams, 'season' | 'seasonType'> = {},
  enabled = false,
) =>
  useQuery({
    queryKey: ['nba-analytics', 'shots', espnId, { season: params.season ?? null, seasonType: params.seasonType ?? 'REG' }],
    queryFn: () => nbaAnalyticsAPI.shots(espnId!, params),
    enabled: enabled && sport === 'nba' && !!espnId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

const pinsKey = (scope: PinScope) => ['nba-analytics', 'pins', scope] as const;

export const useNbaPins = (scope: PinScope) => {
  const authed = useAppStore((s) => s.authStatus === 'authenticated');
  return useQuery({
    queryKey: pinsKey(scope),
    queryFn: () => nbaAnalyticsAPI.getPins(scope),
    enabled: authed,
    staleTime: STALE,
    retry: false,
  });
};

const pinsWriteKey = (scope: PinScope) => ['nba-analytics', 'pins-write', scope] as const;

/**
 * Optimistic pin replace-all against /analytics/nba/pins. `error` is set on failure; show
 * PIN_ERROR_MESSAGE.
 *
 * Writes for one scope run one at a time in click order (mutation scope), so the server always
 * ends with the latest list. The cache is updated optimistically on every click; only the last
 * pending write applies the server's answer, and a failure refetches the server's pins instead
 * of restoring a snapshot that a later click has already replaced.
 */
export const useSetNbaPins = (scope: PinScope) => {
  const qc = useQueryClient();
  const isLastWrite = () => qc.isMutating({ mutationKey: pinsWriteKey(scope) }) <= 1;
  return useMutation({
    mutationKey: pinsWriteKey(scope),
    scope: { id: `nba-analytics-pins-${scope}` },
    mutationFn: (keys: string[]) => nbaAnalyticsAPI.putPins(scope, keys),
    onMutate: async (keys) => {
      await qc.cancelQueries({ queryKey: pinsKey(scope) });
      qc.setQueryData<string[]>(pinsKey(scope), keys);
    },
    onSuccess: (saved) => {
      if (isLastWrite()) qc.setQueryData<string[]>(pinsKey(scope), saved);
      void qc.invalidateQueries({ queryKey: ['nba-analytics', scope === 'player' ? 'player' : 'team'] });
    },
    onError: () => {
      if (isLastWrite()) void qc.invalidateQueries({ queryKey: pinsKey(scope) });
    },
  });
};

/** The 30 NBA teams for search. Static data: fetched once per session. */
export function useNbaTeams(enabled = true) {
  return useQuery({
    queryKey: ['nba-analytics', 'teams'],
    queryFn: () => nbaAnalyticsAPI.teams(),
    enabled,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  });
}

/** League view (season only). */
export function useNbaLeague(window: 'season' | 'l5' = 'season') {
  return useQuery({
    queryKey: ['nba-analytics', 'league', window],
    queryFn: () => nbaAnalyticsAPI.league({ window }),
    staleTime: STALE,
    retry: false,
    placeholderData: keepPreviousData,
  });
}
