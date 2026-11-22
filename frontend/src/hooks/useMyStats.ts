import { useQuery } from '@tanstack/react-query';
import { statsAPI, type MyStats } from '../api/stats';
import { useIsAuthed } from '../auth/session';

export const useMyStats = () => {
  const isAuthed = useIsAuthed();
  return useQuery<MyStats>({
    queryKey: ['my-stats'],
    queryFn: statsAPI.getMyStats,
    staleTime: 60_000,
    refetchOnWindowFocus: true,
    enabled: isAuthed,
  });
};
