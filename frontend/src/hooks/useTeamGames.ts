import { useQuery } from '@tanstack/react-query';
import { teamsAPI } from '../api/client';

/** Team schedule and results; independent of the analytics query so it renders first. */
export const useTeamGames = (sport: 'nfl' | 'nba', teamId: string | undefined, season?: number | null, enabled = true) =>
  useQuery({
    queryKey: ['team-games', sport, teamId, season ?? null],
    queryFn: () => teamsAPI.games(sport, teamId!, season ?? undefined),
    enabled: enabled && !!teamId,
    staleTime: 30 * 1000,
    retry: false,
  });
