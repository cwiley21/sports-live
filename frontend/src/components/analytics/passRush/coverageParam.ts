import { sameParams } from '../public/publicShared';

/**
 * `cov` / `csn` URL parameters: coverage tab and coverage season (Matchups reuses these
 * with `mcov` / `mcsn`). Every value is validated by allow-list (T-25.1-17).
 *
 * Write only from event handlers, never from an effect (the 711b443 URL-replace loop rule).
 * Writers start from the full current params, so `section` and others are preserved.
 */
const COVERAGE_TAB_RE = /^(all|other|[a-z0-9]+(-[a-z0-9]+)*)$/;
const MAX_TAB_LEN = 16;
const DEFAULT_TAB = 'all';

export type CoverageSeasonParam = number | 'total' | null;

type SetParams = (next: URLSearchParams, opts: { replace: true }) => void;

export function parseCov(params: URLSearchParams, name = 'cov'): string {
  const raw = params.get(name);
  if (raw == null || raw.length === 0 || raw.length > MAX_TAB_LEN) return DEFAULT_TAB;
  return COVERAGE_TAB_RE.test(raw) ? raw : DEFAULT_TAB;
}

export function parseCsn(params: URLSearchParams, name = 'csn'): CoverageSeasonParam {
  const raw = params.get(name);
  if (raw === 'total') return 'total';
  if (raw == null || !/^\d{4}$/.test(raw)) return null;
  const n = Number(raw);
  return n >= 2016 && n <= 2100 ? n : null;
}

function commit(params: URLSearchParams, setParams: SetParams, mutate: (n: URLSearchParams) => void) {
  const next = new URLSearchParams(params);
  mutate(next);
  if (sameParams(Object.fromEntries(next), params)) return;
  setParams(next, { replace: true });
}

export function writeCov(params: URLSearchParams, setParams: SetParams, value: string, name = 'cov'): void {
  commit(params, setParams, (n) => {
    if (value === DEFAULT_TAB) n.delete(name);
    else n.set(name, value);
  });
}

export function writeCsn(
  params: URLSearchParams,
  setParams: SetParams,
  value: CoverageSeasonParam,
  name = 'csn',
): void {
  commit(params, setParams, (n) => {
    if (value == null) n.delete(name);
    else n.set(name, String(value));
  });
}
