import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  adminMismatchesAPI,
  type MismatchFilter,
  type MismatchListResponse,
  type MismatchStatus,
} from '../api/adminMismatches';
import { useAppStore } from '../store/appStore';

export const ADMIN_MISMATCHES_KEY = ['admin', 'mismatches'] as const;

export function useMismatches(status: MismatchFilter) {
  const isAdmin = useAppStore(
    (s) => s.authStatus === 'authenticated' && !!s.user?.roles?.includes('admin'),
  );
  return useQuery<MismatchListResponse>({
    queryKey: [...ADMIN_MISMATCHES_KEY, status],
    queryFn: () => adminMismatchesAPI.list(status),
    enabled: isAdmin,
    refetchOnWindowFocus: false,
    staleTime: 30_000,
  });
}

export function useSetMismatchStatus() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { id: number; status: MismatchStatus }) =>
      adminMismatchesAPI.setStatus(v.id, v.status),
    onSuccess: () => qc.invalidateQueries({ queryKey: ADMIN_MISMATCHES_KEY }),
  });
}
