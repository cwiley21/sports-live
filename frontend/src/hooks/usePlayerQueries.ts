import { useQuery, keepPreviousData, type QueryClient } from '@tanstack/react-query';
import { playersAPI, type PlayerSport } from '../api/client';
import { preloadPlayerPage } from '../routes/lazyPages';

const STALE = 5 * 60 * 1000;

const profileKey = (sport: PlayerSport, espnId: string | undefined) => ['player', sport, espnId, 'profile'] as const;
const overviewKey = (sport: PlayerSport, espnId: string | undefined) => ['player', sport, espnId, 'overview'] as const;

export const usePlayerProfile = (sport: PlayerSport, espnId: string | undefined) =>
  useQuery({
    queryKey: profileKey(sport, espnId),
    queryFn: () => playersAPI.profile(sport, espnId!),
    enabled: !!espnId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

export const usePlayerOverview = (sport: PlayerSport, espnId: string | undefined) =>
  useQuery({
    queryKey: overviewKey(sport, espnId),
    queryFn: () => playersAPI.overview(sport, espnId!),
    enabled: !!espnId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });

/** Warm profile + overview caches (and the lazy page chunk) in parallel; fresh data is deduped. */
export function prefetchPlayer(queryClient: QueryClient, sport: PlayerSport, espnId: string): void {
  void preloadPlayerPage();
  void queryClient.prefetchQuery({
    queryKey: profileKey(sport, espnId),
    queryFn: () => playersAPI.profile(sport, espnId),
    staleTime: STALE,
    retry: false,
  });
  void queryClient.prefetchQuery({
    queryKey: overviewKey(sport, espnId),
    queryFn: () => playersAPI.overview(sport, espnId),
    staleTime: STALE,
    retry: false,
  });
}

export const usePlayerGameLog = (
  sport: PlayerSport,
  espnId: string | undefined,
  season: number | null | undefined,
  seasonType?: number,
) =>
  useQuery({
    queryKey: ['player', sport, espnId, 'gamelog', season, seasonType ?? null],
    queryFn: () => playersAPI.gameLog(sport, espnId!, season!, seasonType),
    enabled: !!espnId && season != null,
    placeholderData: keepPreviousData,
    staleTime: STALE,
  });

export const usePlayerSeasons = (sport: PlayerSport, espnId: string | undefined, enabled = true) =>
  useQuery({
    queryKey: ['player', sport, espnId, 'seasons'],
    queryFn: () => playersAPI.seasons(sport, espnId!),
    enabled: !!espnId && enabled,
    staleTime: STALE,
  });

export const usePlayerSplits = (
  sport: PlayerSport,
  espnId: string | undefined,
  season?: number,
  enabled = true,
) =>
  useQuery({
    queryKey: ['player', sport, espnId, 'splits', season ?? 'career'],
    queryFn: () => playersAPI.splits(sport, espnId!, season),
    enabled: !!espnId && enabled,
    placeholderData: keepPreviousData,
    staleTime: STALE,
  });

export const usePlayerVsOpponent = (
  sport: PlayerSport,
  espnId: string | undefined,
  opponentTeamId: string | null | undefined,
  season?: number,
) =>
  useQuery({
    queryKey: ['player', sport, espnId, 'vs', opponentTeamId, season ?? 'all'],
    queryFn: () => playersAPI.vsOpponent(sport, espnId!, opponentTeamId!, season),
    enabled: !!espnId && !!opponentTeamId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
  });

/** Caller should debounce `q`. Queries need >= 2 chars. */
export const usePlayerSearch = (q: string, sport?: PlayerSport) =>
  useQuery({
    queryKey: ['player', 'search', sport ?? 'all', q],
    queryFn: () => playersAPI.search(q, sport),
    enabled: q.trim().length >= 2,
    placeholderData: keepPreviousData,
    staleTime: STALE,
  });

export const usePlayerNews = (sport: PlayerSport, espnId: string | undefined) =>
  useQuery({
    queryKey: ['player', sport, espnId, 'news'] as const,
    queryFn: () => playersAPI.news(sport, espnId!),
    enabled: !!espnId,
    staleTime: STALE,
    retry: false,
  });
