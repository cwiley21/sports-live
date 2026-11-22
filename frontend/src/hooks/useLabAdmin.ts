import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { labAdminAPI, type ModelVersionsResponse } from '../api/labClient';
import { useAppStore } from '../store/appStore';
import { useLabScope } from './useLab';

export const LAB_VERSIONS_KEY = ['lab', 'versions'] as const;

export function useLabVersions() {
  const scope = useLabScope();
  const allowed = useAppStore(
    (s) =>
      s.authStatus === 'authenticated' &&
      (!!s.user?.roles?.includes('admin') || !!s.user?.roles?.includes('analyst')),
  );
  return useQuery<ModelVersionsResponse>({
    queryKey: [...LAB_VERSIONS_KEY, scope],
    queryFn: () => labAdminAPI.listVersions(),
    enabled: allowed,
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
}

function useReread() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: LAB_VERSIONS_KEY });
}

export function useFreezeModel() {
  const reread = useReread();
  return useMutation({
    mutationFn: (modelKey: string) => labAdminAPI.freezeModel(modelKey),
    onSettled: reread,
  });
}

export function usePublishVersion() {
  const reread = useReread();
  return useMutation({
    mutationFn: (versionId: number) => labAdminAPI.publish(versionId),
    onSettled: reread,
  });
}

export function useRetireVersion() {
  const reread = useReread();
  return useMutation({
    mutationFn: (versionId: number) => labAdminAPI.retire(versionId),
    onSettled: reread,
  });
}

/** Freeze one reviewed run; the versions and runs lists are re-read whatever the outcome. */
export function useFreezeRun() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (runId: number) => labAdminAPI.freezeRun(runId),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: LAB_VERSIONS_KEY });
      void qc.invalidateQueries({ queryKey: ['lab'] });
    },
  });
}
