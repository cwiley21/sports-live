import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { nbaPublicAPI } from '../api/nbaPublic';

const STALE = 5 * 60 * 1000;

export const useNbaSeasons = () =>
  useQuery({
    queryKey: ['nba-public', 'seasons'],
    queryFn: () => nbaPublicAPI.seasons(),
    staleTime: STALE,
    retry: false,
  });

/** The games of one US Eastern date. */
export const useNbaSlate = (date: string | null) =>
  useQuery({
    queryKey: ['nba-public', 'slate', date],
    queryFn: () => nbaPublicAPI.slate(date!),
    enabled: !!date,
    staleTime: STALE,
    retry: false,
  });

/** Season and date of one ESPN game, for deep links that carry only `game`. */
export const useNbaGameLookup = (espnId: string | null, enabled: boolean) =>
  useQuery({
    queryKey: ['nba-public', 'lookup', espnId],
    queryFn: () => nbaPublicAPI.lookup(espnId!),
    enabled: enabled && !!espnId,
    staleTime: STALE,
    retry: false,
  });

/** Published models for one NBA game. */
export const useNbaGameModels = (sport: string, gameId: string | undefined, enabled = true) =>
  useQuery({
    queryKey: ['nba-public', 'models', gameId],
    queryFn: () => nbaPublicAPI.models(gameId!),
    enabled: enabled && sport === 'nba' && !!gameId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });
