import { useQuery } from '@tanstack/react-query';
import { bankrollAPI, type Bankroll } from '../api/client';
import { useIsAuthed } from '../auth/session';

// One shared bankroll across all sports (GET /bankroll).
export const useBankroll = () => {
  const isAuthed = useIsAuthed();
  return useQuery<Bankroll>({
    queryKey: ['bankroll'],
    queryFn: () => bankrollAPI.get(),
    refetchInterval: 1000 * 60,
    enabled: isAuthed,
  });
};
