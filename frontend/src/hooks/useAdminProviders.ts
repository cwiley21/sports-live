import { useMutation, useQuery } from '@tanstack/react-query';
import { adminProvidersAPI, type ProvidersResponse } from '../api/adminProviders';
import { useAppStore } from '../store/appStore';

export const ADMIN_PROVIDERS_KEY = ['admin', 'providers'] as const;

/** Fetched on mount and by refetch() only: no polling, no focus refetch. */
export function useProviderStatus() {
  const isAdmin = useAppStore(
    (s) => s.authStatus === 'authenticated' && !!s.user?.roles?.includes('admin'),
  );
  return useQuery<ProvidersResponse>({
    queryKey: ADMIN_PROVIDERS_KEY,
    queryFn: () => adminProvidersAPI.status(),
    enabled: isAdmin,
    refetchOnWindowFocus: false,
    staleTime: Infinity,
  });
}

/** No auto-invalidate: the panel shows per-row results and refetches on Refresh status. */
export function useRetryJob() {
  return useMutation({ mutationFn: (jobId: number) => adminProvidersAPI.retry(jobId) });
}
