import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { adminIdsAPI, type LinkDetail, type LinkListParams, type LinkListResponse } from '../api/adminIds';
import { useAppStore } from '../store/appStore';

export const ADMIN_LINKS_KEY = ['admin', 'links'] as const;

function useIsAdmin(): boolean {
  return useAppStore((s) => s.authStatus === 'authenticated' && !!s.user?.roles?.includes('admin'));
}

export function useLinkList(params: LinkListParams) {
  const isAdmin = useIsAdmin();
  return useQuery<LinkListResponse>({
    queryKey: [...ADMIN_LINKS_KEY, 'list', params],
    queryFn: () => adminIdsAPI.list(params),
    enabled: isAdmin,
    refetchOnWindowFocus: false,
    staleTime: 30_000,
  });
}

export function useLinkDetail(id: number | null) {
  const isAdmin = useIsAdmin();
  return useQuery<LinkDetail>({
    queryKey: [...ADMIN_LINKS_KEY, 'detail', id],
    queryFn: () => adminIdsAPI.get(id as number),
    enabled: isAdmin && id !== null,
    refetchOnWindowFocus: false,
    staleTime: 30_000,
  });
}

function useInvalidate() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ADMIN_LINKS_KEY });
}

export function useConfirmLink() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (v: { id: number; candidateKey: string }) =>
      adminIdsAPI.confirm(v.id, v.candidateKey),
    onSuccess: invalidate,
  });
}

export function useRejectLink() {
  const invalidate = useInvalidate();
  return useMutation({ mutationFn: (id: number) => adminIdsAPI.reject(id), onSuccess: invalidate });
}

export function useCreateLink() {
  const invalidate = useInvalidate();
  return useMutation({ mutationFn: (id: number) => adminIdsAPI.create(id), onSuccess: invalidate });
}

export function useReviewConflict() {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (id: number) => adminIdsAPI.reviewConflict(id),
    onSuccess: invalidate,
  });
}
