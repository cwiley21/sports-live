import { useState } from 'react';
import { keepPreviousData, queryOptions, useQuery, type QueryClient } from '@tanstack/react-query';
import {
  apiClient,
  type GameDetailData,
  type GamesResponse,
  type PlaysResponse,
} from '../api/client';
import { apiPath, type SportId } from '../config/sports';
import { useLiveStream } from './useLiveStream';

export type { Game, GamesResponse, GameDetailData } from '../api/client';

const IMMINENT_MS = 15 * 60 * 1000;
const POLL_MS = 30_000;
export const DETAIL_POLL_MS = 15_000;

// Shared by useScoreboard (and anything prefetching the slate): both use the [sport,'games'] cache key.
export const scoreboardQueryOptions = (sport: SportId) =>
  queryOptions<GamesResponse>({
    queryKey: [sport, 'games'],
    queryFn: async () => (await apiClient.get(apiPath(sport, '/games'))).data,
    staleTime: 30_000,
  });

const isLiveOrImminent = (g: { isLive: boolean; startTime: string | null }) => {
  if (g.isLive) return true;
  if (!g.startTime) return false;
  const t = new Date(g.startTime).getTime();
  if (Number.isNaN(t)) return false;
  const delta = t - Date.now();
  return delta <= IMMINENT_MS && delta > -IMMINENT_MS;
};

/**
 * Slate for a sport. Opens ONE scoreboard SSE stream only while a game is live or starts within
 * ~15 minutes; polls every 30s whenever the stream is not delivering. Keeps previous data.
 */
export function useScoreboard(sport: SportId | null) {
  const active: SportId = sport ?? 'nfl';
  const [streamHealthy, setStreamHealthy] = useState(false);
  const query = useQuery<GamesResponse>({
    ...scoreboardQueryOptions(active),
    enabled: !!sport,
    placeholderData: keepPreviousData,
    refetchInterval: streamHealthy ? false : POLL_MS,
  });
  const shouldStream = !!sport && !!query.data?.games.some(isLiveOrImminent);
  const healthy = useLiveStream<GamesResponse>(
    shouldStream ? `/stream/scoreboard?sport=${active}` : null,
    [active, 'games'],
    'scoreboard',
    setStreamHealthy,
  );
  return { ...query, streamHealthy: healthy };
}

const gameDetailQueryOptions = (sport: SportId, id: string | undefined) =>
  queryOptions<GameDetailData>({
    queryKey: [sport, 'game', id],
    queryFn: async () => (await apiClient.get(apiPath(sport, `/games/${id}`))).data,
  });

/** Warm the detail cache for a game (hover/focus/touch). Never opens an SSE stream. */
export function prefetchGame(queryClient: QueryClient, sport: SportId, id: string): void {
  void queryClient.prefetchQuery({ ...gameDetailQueryOptions(sport, id), staleTime: 15_000 });
}

/** Game detail. Streams update events while live/imminent; polls 15s when live and stream is down. */
export function useGameDetail(sport: SportId | null, id: string | undefined) {
  const active: SportId = sport ?? 'nfl';
  const [streamHealthy, setStreamHealthy] = useState(false);
  const key = [active, 'game', id];
  const query = useQuery<GameDetailData>({
    ...gameDetailQueryOptions(active, id),
    enabled: !!sport && !!id,
    placeholderData: keepPreviousData,
    refetchInterval: (q) => {
      if (streamHealthy) return false;
      return q.state.data?.status?.state === 'in' ? DETAIL_POLL_MS : false;
    },
  });
  const state = query.data?.status?.state;
  const shouldStream = !!sport && !!id && (state === 'in' || state === 'pre');
  const healthy = useLiveStream<GameDetailData>(
    shouldStream ? apiPath(active, `/games/${id}/stream`) : null,
    key,
    'update',
    setStreamHealthy,
  );
  return { ...query, streamHealthy: healthy };
}

export function useGamePlays(sport: SportId | null, id: string | undefined, limit = 50, offset = 0) {
  const active: SportId = sport ?? 'nfl';
  return useQuery<PlaysResponse>({
    queryKey: [active, 'game', id, 'plays', limit, offset],
    queryFn: async () =>
      (await apiClient.get(apiPath(active, `/games/${id}/plays`), { params: { limit, offset } })).data,
    enabled: !!sport && !!id,
    placeholderData: keepPreviousData,
  });
}
