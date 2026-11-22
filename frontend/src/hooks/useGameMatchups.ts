import { useQuery, keepPreviousData } from '@tanstack/react-query';
import { teamsAPI } from '../api/client';
import type { SportId } from '../config/sports';

const STALE = 5 * 60 * 1000;

/** One request per game: top players per team plus rank-paired matchups. */
export const useGameMatchups = (
  sport: SportId,
  homeTeamId: string | null | undefined,
  awayTeamId: string | null | undefined,
) =>
  useQuery({
    queryKey: ['matchups', sport, homeTeamId, awayTeamId],
    queryFn: () => teamsAPI.matchupPlayers(sport, homeTeamId!, awayTeamId!),
    enabled: !!homeTeamId && !!awayTeamId,
    placeholderData: keepPreviousData,
    staleTime: STALE,
    retry: false,
  });
