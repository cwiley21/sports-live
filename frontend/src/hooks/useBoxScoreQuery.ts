import { useQuery, keepPreviousData } from '@tanstack/react-query';
import { apiClient, type BoxScoreResponse } from '../api/client';
import { apiPath, type SportId } from '../config/sports';

export type {
  BoxScoreResponse,
  BoxScoreTeam,
  BoxCategory,
  BoxAthlete,
} from '../api/client';

export const useBoxScore = (
  gameId: string,
  sport: SportId,
  enabled: boolean,
  isLive: boolean,
) => {
  return useQuery<BoxScoreResponse>({
    queryKey: [sport, 'boxscore', gameId],
    queryFn: async () => (await apiClient.get(apiPath(sport, `/games/${gameId}/boxscore`))).data,
    enabled,
    placeholderData: keepPreviousData,
    refetchInterval: isLive ? 1000 * 30 : false,
  });
};
