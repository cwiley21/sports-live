import { keepPreviousData, useQuery } from '@tanstack/react-query';
import {
  sportradarPreviewAPI,
  type PreviewParams,
  type PreviewResponse,
} from '../api/sportradarPreview';
import { useAppStore } from '../store/appStore';

export const SPORTRADAR_PREVIEW_KEY = ['sportradar', 'preview'] as const;

/** One request per filter change: no polling, no focus refetch. Server gate is authoritative. */
export function useSportradarPreview(params: PreviewParams) {
  const allowed = useAppStore(
    (s) =>
      s.authStatus === 'authenticated' &&
      (!!s.user?.roles?.includes('analyst') || !!s.user?.roles?.includes('admin')),
  );
  return useQuery<PreviewResponse>({
    queryKey: [...SPORTRADAR_PREVIEW_KEY, params],
    queryFn: () => sportradarPreviewAPI.list(params),
    enabled: allowed,
    refetchOnWindowFocus: false,
    staleTime: 30_000,
    placeholderData: keepPreviousData,
  });
}
