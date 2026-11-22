import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RUNS_PAGE_SIZE, labAPI, labExportAPI, type CatalogQuery, type ExportFilters, type ExportView, type LabSpec, type RunVisibility, type RunView } from '../api/labClient';
import { useAppStore } from '../store/appStore';

/** True only once the session is authenticated with the analyst or admin role. */
export function useLabAllowed(): boolean {
  return useAppStore(
    (s) =>
      s.authStatus === 'authenticated' &&
      (!!s.user?.roles?.includes('admin') || !!s.user?.roles?.includes('analyst')),
  );
}

type ScopeState = { user: { user_id?: number | string | null; roles?: string[] } | null };

/**
 * The viewer and their Lab roles as one key part. It is in every Lab query key, so a role change
 * (an admin downgraded to analyst) switches to fresh keys instead of showing what the old role saw.
 */
export const labScopeOf = (s: ScopeState): string =>
  `${s.user?.user_id ?? 'none'}|${(s.user?.roles ?? [])
    .filter((r) => r === 'admin' || r === 'analyst')
    .sort()
    .join(',')}`;

export function useLabScope(): string {
  return useAppStore(labScopeOf);
}

const isOpen = (r: RunView) => r.status === 'queued' || r.status === 'running';

const pageVisible = () => typeof document !== 'undefined' && document.visibilityState === 'visible';

const pollWhileOpen = (runs: RunView[] | undefined): number | false =>
  runs?.some(isOpen) && pageVisible() ? 5000 : false;

export function useLabCatalog(q: CatalogQuery) {
  const scope = useLabScope();
  const allowed = useLabAllowed();
  return useQuery({
    queryKey: ['lab', scope, 'catalog', q.sport, q.target, q.variant],
    queryFn: () => labAPI.catalog(q),
    enabled: allowed,
    staleTime: 5 * 60 * 1000,
  });
}

export interface LabRunsPage {
  runs: RunView[];
  /** True when the last page was full, so older runs may exist past what is loaded. */
  hasMore: boolean;
}

/**
 * The newest `pages` pages of runs (RUNS_PAGE_SIZE each), concatenated. Raising `pages` loads
 * older runs; while it loads, the runs already shown stay on screen.
 */
export function useLabRuns(pages = 1) {
  const scope = useLabScope();
  const allowed = useLabAllowed();
  const n = Math.max(1, Math.floor(pages));
  return useQuery<LabRunsPage>({
    queryKey: ['lab', scope, 'runs', n],
    queryFn: async () => {
      const runs: RunView[] = [];
      const seen = new Set<number>();
      let hasMore = false;
      for (let i = 0; i < n; i += 1) {
        const page = (await labAPI.listRuns(RUNS_PAGE_SIZE, i * RUNS_PAGE_SIZE)).runs ?? [];
        for (const r of page) {
          if (!seen.has(r.id)) {
            seen.add(r.id);
            runs.push(r);
          }
        }
        hasMore = page.length === RUNS_PAGE_SIZE;
        if (!hasMore) break;
      }
      return { runs, hasMore };
    },
    enabled: allowed,
    staleTime: 0,
    // Keep the shown list while the next page loads, but never across a viewer or role change.
    placeholderData: (prev, prevQuery) => (prevQuery?.queryKey[1] === scope ? prev : undefined),
    refetchInterval: (query) => pollWhileOpen(query.state.data?.runs),
  });
}

export function useLabRun(id: number | null) {
  const scope = useLabScope();
  const allowed = useLabAllowed();
  return useQuery({
    queryKey: ['lab', scope, 'run', id],
    queryFn: () => labAPI.getRun(id as number),
    enabled: allowed && id !== null,
    // A 404 (run_unavailable) is final: show the missing-run state at once instead of retrying.
    retry: (count, err) => (err as { response?: { status?: number } })?.response?.status !== 404 && count < 1,
    staleTime: 0,
    refetchInterval: (query) => {
      const r = query.state.data;
      return r && isOpen(r) && pageVisible() ? 5000 : false;
    },
  });
}

export function useCreateRun() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { spec: LabSpec; visibility: RunVisibility }) => labAPI.createRun(body),
    onSettled: () => qc.invalidateQueries({ queryKey: ['lab'] }),
  });
}

const exportOpen = (e: ExportView) => e.status === 'queued' || e.status === 'running';

export function useExportDatasets() {
  const scope = useLabScope();
  const allowed = useLabAllowed();
  return useQuery({
    queryKey: ['lab', scope, 'export-datasets'],
    queryFn: () => labExportAPI.datasets(),
    enabled: allowed,
    staleTime: 5 * 60 * 1000,
  });
}

/** Polls every 5 seconds only while an export is queued or running and the page is visible. */
export function useExports() {
  const scope = useLabScope();
  const allowed = useLabAllowed();
  return useQuery({
    queryKey: ['lab', scope, 'exports'],
    queryFn: () => labExportAPI.list(),
    enabled: allowed,
    staleTime: 0,
    refetchInterval: (query) =>
      query.state.data?.exports?.some(exportOpen) &&
      typeof document !== 'undefined' &&
      document.visibilityState === 'visible'
        ? 5000
        : false,
  });
}

export function useCreateExport() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { dataset: string; format: string; filters: ExportFilters }) => labExportAPI.create(body),
    onSettled: () => qc.invalidateQueries({ queryKey: ['lab'] }),
  });
}
