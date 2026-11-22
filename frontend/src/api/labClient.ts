import type { AxiosError } from 'axios';
import { adminHttp, refreshRolesOnForbidden } from './adminClient';
import { apiClient } from './client';

export interface GateView {
  ok: boolean;
  reasons: string[];
  mode: 'provisional' | 'live' | string;
  notes: string[];
  n_graded: number;
  min_predictions: number;
  backtest_ok: boolean;
  backtest: { n_predictions?: number | null } & Record<string, unknown> | null;
  ci_lo: number | null;
  ci_hi: number | null;
  brier_skill: number | null;
  n_with_market: number | null;
}

export interface PublishedView {
  publication_id: number;
  published_at: string | null;
  published_by: string;
  mode: string;
  record_mode: string | null;
}

export interface LabVersionView {
  id: number;
  model_key: string;
  display_name: string;
  variant: string;
  version: number;
  created_at: string | null;
  created_by: string;
  spec_hash: string;
  backtest_run_id: number | null;
  published: PublishedView | null;
  gate: GateView;
}

export interface RegistryEntry {
  model_key: string;
  display_name: string;
  sport: string;
  variant: string;
  live_only: boolean;
  latest_version: number | null;
  backtest: { run_id: number; n_predictions: number | null } | null;
}

export interface ModelVersionsResponse {
  versions: LabVersionView[];
  gate_settings: { min_predictions: number; require_ci: boolean };
  registry: RegistryEntry[];
}

type Body = { detail?: unknown; error?: unknown; code?: unknown; gate?: unknown };

function bodyOf(err: unknown): Body | null {
  const d = (err as AxiosError<Body> | undefined)?.response?.data;
  return d && typeof d === 'object' ? d : null;
}

function nested(err: unknown): Record<string, unknown> | null {
  const b = bodyOf(err);
  if (!b) return null;
  for (const c of [b.detail, b.error, b]) {
    if (c && typeof c === 'object') return c as Record<string, unknown>;
  }
  return null;
}

/** The gate carried by a 409 gate_not_met response, wherever the envelope nests it. */
export function gateFromError(err: unknown): GateView | null {
  const n = nested(err);
  const g = n?.gate ?? bodyOf(err)?.gate;
  return g && typeof g === 'object' ? (g as GateView) : null;
}

/** A machine code is lower snake case; HTTP_404, INTERNAL_ERROR and prose messages are not. */
const CODE_RE = /^[a-z][a-z0-9_]*$/;

/**
 * Every machine code an error body carries, most specific first. Reads both the older
 * {"error": code, "code": "HTTP_404"} / {"detail": code} shapes and the newer {"error", "code"} one.
 */
export function labErrorCodes(err: unknown): string[] {
  const status = (err as AxiosError | undefined)?.response?.status;
  if (status === undefined) return ['network'];
  const b = bodyOf(err);
  const n = nested(err);
  const out: string[] = [];
  for (const c of [n?.error, b?.error, b?.detail, n?.code, b?.code]) {
    if (typeof c === 'string' && CODE_RE.test(c) && !out.includes(c)) out.push(c);
  }
  out.push(`http_${status}`);
  return out;
}

/** The fixed error code of a 409/404 response (gate_not_met, already_published, ...). */
export function labErrorCode(err: unknown): string {
  return labErrorCodes(err)[0];
}

/** Shown when POST /lab/runs or a queued export answers 503 lab_runner_disabled. */
export const LAB_PAUSED_COPY = 'Lab jobs are paused on this server. Try again later.';

/** True when the error body carries this code anywhere (as error, detail or code). */
export function hasLabErrorCode(err: unknown, code: string): boolean {
  return labErrorCodes(err).includes(code);
}

export const labAdminAPI = {
  listVersions: () => adminHttp.get<ModelVersionsResponse>('/lab/model-versions'),
  freezeModel: (modelKey: string) =>
    adminHttp.post<{ id: number; version: number }>(`/lab/models/${encodeURIComponent(modelKey)}/freeze`),
  publish: (versionId: number) => adminHttp.post<unknown>(`/lab/model-versions/${versionId}/publish`),
  retire: (versionId: number) => adminHttp.post<unknown>(`/lab/model-versions/${versionId}/retire`),
  freezeRun: (runId: number) =>
    adminHttp.post<{ id: number; version: number }>(`/lab/runs/${encodeURIComponent(String(runId))}/freeze`),
};

// ---- analyst runs and the catalog (plan 15.1-23) ----

export type RunStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'timed_out';
export type RunVisibility = 'private' | 'public';

export interface RunSummary {
  sport: string | null;
  target: string | null;
  stat: string | null;
  variant: string | null;
  model_type: string | null;
  n_features: number;
  first_test_season: number | null;
  last_season: number | null;
}

export interface RunView {
  id: number;
  status: RunStatus;
  visibility: RunVisibility;
  creator: string | null;
  mine: boolean;
  summary: RunSummary;
  spec: LabSpec | null;
  requested_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  progress: { folds_done?: number | null; folds_total?: number | null } | null;
  time_limit_seconds: number | null;
  error: string | null;
  artifact_available?: boolean;
  artifact_note?: string | null;
  frozen_version_id?: number | null;
  results?: RunResults | null;
}

export interface BinaryScore {
  n?: number | null;
  brier?: number | null;
  log_loss?: number | null;
  accuracy?: number | null;
  accuracy_ci?: [number, number] | number[] | null;
}

export interface CalibrationBin {
  lo: number;
  hi: number;
  n: number;
  mean_p: number | null;
  frac_pos: number | null;
}

export interface ContinuousScore {
  n?: number | null;
  mae?: number | null;
  rmse?: number | null;
  r2_vs_train_mean?: number | null;
}

export interface BaselineDiff {
  n_common?: number | null;
  mae_diff?: number | null;
  ci?: number[] | null;
}

export interface FoldRow {
  season?: number | null;
  block?: number | string | null;
  cutoff?: string | null;
  n_train?: number | null;
  n_test?: number | null;
  status?: string | null;
  n_folds?: number | null;
}

export interface InterpretItem {
  feature: string;
  value: number;
}

export interface RunResults {
  results_version?: number;
  target_kind?: 'binary' | 'continuous' | string;
  overall?: Record<string, BinaryScore | null> | null;
  common?: Record<string, BinaryScore | null> | null;
  by_season?: Record<string, Record<string, BinaryScore | null> | null> | null;
  skill_vs_market?: number | null;
  skill_ci?: number[] | null;
  n_common?: number | null;
  skill_ci_includes_zero?: boolean | null;
  calibration?: CalibrationBin[] | null;
  metrics?: {
    model?: ContinuousScore | null;
    baselines?: Record<string, ContinuousScore | null> | null;
    vs_baseline?: Record<string, BaselineDiff | null> | null;
  } | null;
  interpret?: { method?: string | null; intercept?: number | null; items?: InterpretItem[] | null } | null;
  folds?: FoldRow[] | null;
  feature_coverage?: Record<string, number> | null;
  coverage?: Record<string, unknown> | null;
  n_predictions?: number | null;
  first_test_season?: number | null;
  last_test_season?: number | null;
  n_folds?: number | null;
  skipped_folds?: number | null;
  elapsed_seconds?: number | null;
}

export interface LabSpec {
  sport: string;
  target: string;
  stat?: string | null;
  variant: string;
  features: string[];
  first_test_season: number;
  last_season?: number | null;
  model_type: string;
  params?: Record<string, number>;
}

export interface CatalogFeature {
  key: string;
  label: string;
  family: string;
  sources: string[];
  available_rule: string;
  uses_market: boolean;
  min_season: number | null;
}

export interface ParamBound {
  type: 'int' | 'float';
  min: number;
  max: number;
  default: number;
}

export interface CatalogPreset {
  id: string;
  name: string;
  description: string;
  spec: LabSpec;
}

export interface CatalogResponse {
  features: CatalogFeature[];
  model_types: string[];
  params: Record<string, Record<string, ParamBound>>;
  seasons: { first_test_min: number; max: number; max_span: number };
  limits: { max_features: number };
  presets?: CatalogPreset[];
}

export interface CatalogQuery {
  sport: string;
  target: string;
  variant: string;
}

export interface LabSpecError {
  error: string;
  code: string | null;
  field: string | null;
}

/** The 422 invalid_spec body ({error, code, field}), read from the body or from a nested detail. */
export function labSpecError(err: unknown): LabSpecError | null {
  const status = (err as AxiosError | undefined)?.response?.status;
  if (status !== 422) return null;
  const n = nested(err);
  const b = bodyOf(err) as Record<string, unknown> | null;
  for (const c of [b, n]) {
    if (c && typeof c.error === 'string') {
      return {
        error: c.error,
        code: typeof c.code === 'string' ? c.code : null,
        field: typeof c.field === 'string' ? c.field : null,
      };
    }
  }
  return { error: 'invalid_spec', code: null, field: null };
}

/** The server's largest runs page (src/lab/runs.py MAX_LIST_LIMIT). */
export const RUNS_PAGE_SIZE = 50;

export const labAPI = {
  listRuns: (limit = RUNS_PAGE_SIZE, offset = 0) =>
    adminHttp.get<{ runs: RunView[] }>('/lab/runs', { limit, offset }),
  getRun: (id: number) => adminHttp.get<RunView>(`/lab/runs/${id}`),
  catalog: (q: CatalogQuery) => adminHttp.get<CatalogResponse>('/lab/catalog', { ...q }),
  createRun: (body: { spec: LabSpec; visibility: RunVisibility }) =>
    adminHttp.post<RunView>('/lab/runs', body),
};

// ---- exports (plan 15.1-26) ----

export type ExportStatus = 'queued' | 'running' | 'done' | 'failed' | 'expired';
export type ExportFilters = Record<string, string | number>;

export interface ExportColumn {
  name: string;
  kind: string;
}

export interface ExportFilterDef {
  name: string;
  kind: 'int' | 'choice' | 'str' | 'date' | string;
  choices?: string[];
  min?: number;
  max?: number;
  pattern_hint?: string;
}

export interface ExportDatasetDef {
  id: string;
  label: string;
  restricted: boolean;
  columns: ExportColumn[];
  filters: ExportFilterDef[];
  formats: string[];
}

export interface ExportDatasetsResponse {
  datasets: ExportDatasetDef[];
  formats: string[];
  provenance_columns: string[];
}

export interface ExportView {
  id: number;
  dataset: string;
  format: string;
  mode: 'inline' | 'queued' | string;
  status: ExportStatus;
  row_count: number | null;
  size_bytes: number | null;
  error: string | null;
  filters?: ExportFilters;
  requested_at: string | null;
  finished_at: string | null;
  expires_at: string | null;
  download_url: string | null;
}

export interface ExportFile {
  blob: Blob;
  filename: string;
}

/** export is null when the 202 body could not be read; the export was still queued on the server. */
export type CreateExportResult = { kind: 'file'; file: ExportFile } | { kind: 'queued'; export: ExportView | null };

async function readQueued(data: Blob): Promise<ExportView | null> {
  try {
    const v: unknown = JSON.parse(await data.text());
    return v && typeof v === 'object' ? (v as ExportView) : null;
  } catch {
    return null;
  }
}

export interface ExportFieldError {
  field: string | null;
  code: string | null;
}

/** A fallback file name that keeps the format's extension, so the OS still knows the file type. */
export const exportFallbackName = (format: string | null | undefined): string =>
  format && /^[a-z0-9]{1,10}$/.test(format) ? `export.${format}` : 'export';

/** The server's Content-Disposition file name, reduced to a safe base name; never client input. */
export function fileNameFrom(header: unknown, fallback = 'export'): string {
  if (typeof header !== 'string') return fallback;
  const m = /filename="?([^";]+)"?/i.exec(header);
  const name = (m?.[1] ?? '').split(/[\/]/).pop() ?? '';
  return /^[A-Za-z0-9._-]{1,100}$/.test(name) ? name : fallback;
}

/**
 * A blob error body is turned back into JSON so the shared error readers work on it. These calls
 * skip adminHttp (they need blob responses), so a 403 refreshes the session roles here.
 */
async function unblobError(err: unknown): Promise<never> {
  await refreshRolesOnForbidden(err);
  const res = (err as AxiosError | undefined)?.response;
  if (res && typeof Blob !== 'undefined' && res.data instanceof Blob) {
    try {
      res.data = JSON.parse(await res.data.text());
    } catch {
      res.data = {};
    }
  }
  throw err;
}

/** The 422 invalid_export body ({error, code, field}); null for any other failure. */
export function exportFieldError(err: unknown): ExportFieldError | null {
  const e = labSpecError(err);
  return e ? { field: e.field, code: e.code } : null;
}

export const labExportAPI = {
  datasets: () => adminHttp.get<ExportDatasetsResponse>('/lab/exports/datasets'),
  list: () => adminHttp.get<{ exports: ExportView[] }>('/lab/exports'),
  get: (id: number) => adminHttp.get<ExportView>(`/lab/exports/${id}`),
  async create(body: { dataset: string; format: string; filters: ExportFilters }): Promise<CreateExportResult> {
    let res;
    try {
      res = await apiClient.request<Blob>({
        method: 'POST',
        url: '/lab/exports',
        data: body,
        headers: { 'X-Requested-With': 'nfl-live' },
        responseType: 'blob',
      });
    } catch (err) {
      return unblobError(err);
    }
    // Read the 202 body outside the request's catch: a body that fails to parse must not turn an
    // export the server already queued into a failure (a retry would queue a second one).
    if (res.status === 202) return { kind: 'queued', export: await readQueued(res.data) };
    return {
      kind: 'file',
      file: { blob: res.data, filename: fileNameFrom(res.headers['content-disposition'], exportFallbackName(body.format)) },
    };
  },
  async download(id: number, format?: string): Promise<ExportFile> {
    try {
      const res = await apiClient.request<Blob>({
        method: 'GET',
        url: `/lab/exports/${id}/download`,
        headers: { 'X-Requested-With': 'nfl-live' },
        responseType: 'blob',
      });
      return { blob: res.data, filename: fileNameFrom(res.headers['content-disposition'], exportFallbackName(format)) };
    } catch (err) {
      return unblobError(err);
    }
  },
};

/** Save a blob through a temporary object URL, then release it. */
export function saveBlob(file: ExportFile): void {
  const url = URL.createObjectURL(file.blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = file.filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
