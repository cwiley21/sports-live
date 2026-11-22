import { useQuery } from '@tanstack/react-query';
import { apiClient, GameOdds, PlayerProp, type LiveOdds } from '../api/client';
import { apiPath, type SportId } from '../config/sports';

// Sport-parameterized hooks: always called unconditionally; `sport` may be null while the shell picks a default.

export const useGameOdds = (sport: SportId | null, gameId: string, enabled = true) => {
  return useQuery<GameOdds>({
    queryKey: [sport, 'games', gameId, 'odds'],
    queryFn: async () => (await apiClient.get(apiPath(sport as SportId, `/games/${gameId}/odds`))).data,
    enabled: enabled && !!sport && !!gameId,
    retry: false,
    staleTime: 60_000,
  });
};

export async function fetchLiveOdds(sport: SportId, gameId: string): Promise<LiveOdds> {
  return (await apiClient.get(apiPath(sport, `/games/${gameId}/live-odds`))).data;
}

// Enabling sends one request. Do not also refetch when expanding a live row.
export const useLiveOdds = (sport: SportId | null, gameId: string, enabled: boolean) =>
  useQuery<LiveOdds>({
    queryKey: [sport, 'games', gameId, 'live-odds'],
    queryFn: () => fetchLiveOdds(sport as SportId, gameId),
    enabled: enabled && !!sport && !!gameId,
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });

export const useGameProps = (sport: SportId | null, gameId: string) => {
  return useQuery<PlayerProp[]>({
    queryKey: [sport, 'games', gameId, 'props'],
    queryFn: async () => (await apiClient.get(apiPath(sport as SportId, `/games/${gameId}/props`))).data,
    enabled: !!sport && !!gameId,
    retry: false,
  });
};

export const useAllProps = (sport: SportId | null) => {
  return useQuery<PlayerProp[]>({
    queryKey: [sport, 'props', 'all'],
    queryFn: async () => (await apiClient.get(apiPath(sport as SportId, '/props'))).data,
    enabled: !!sport,
    retry: false,
  });
};
