import { useQuery } from '@tanstack/react-query';
import { apiClient } from '../api/client';
import { useIsAuthed } from '../auth/session';
import type { UserPredictionsResponse } from './usePredictionsQuery';

/** The current user's picks on a single game (sport-agnostic endpoint). */
export const useMyPicks = (gameId: string | undefined, live = false) => {
  const isAuthed = useIsAuthed();
  return useQuery<UserPredictionsResponse>({
    queryKey: ['my-picks', gameId],
    queryFn: async () => (await apiClient.get('/my-predictions', { params: { game_id: gameId } })).data,
    enabled: isAuthed && !!gameId,
    // Poll only during a live game while any SGP is unsettled, so live leg values stay fresh.
    refetchInterval: (query) =>
      live &&
      query.state.data?.predictions.some(
        (p) => p.prediction_type === 'sgp' && !p.sgp_result && p.sgp_legs?.some((l) => l.leg_status === 'pending'),
      )
        ? 30000
        : false,
  });
};
