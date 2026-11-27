import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { standingsAPI, type StandingsSport } from '../api/standings';

const STALE = 5 * 60 * 1000;

/** The sport whose season is most relevant today (server decides). */
export const useDefaultSport = () =>
  useQuery({
    queryKey: ['standings', 'default-sport'],
    queryFn: () => standingsAPI.defaultSport(),
    staleTime: STALE,
    retry: false,
  });

export const useStandings = (sport: StandingsSport) =>
  useQuery({
    queryKey: ['standings', sport],
    queryFn: () => standingsAPI.standings(sport),
    staleTime: STALE,
    retry: false,
    placeholderData: keepPreviousData,
  });

export const useBracket = (sport: StandingsSport, enabled: boolean) =>
  useQuery({
    queryKey: ['standings', sport, 'bracket'],
    queryFn: () => standingsAPI.bracket(sport),
    enabled,
    staleTime: STALE,
    retry: false,
    placeholderData: keepPreviousData,
  });
