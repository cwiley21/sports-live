import { sameParams } from '../public/publicShared';

/**
 * Season URL parameters for the field views:
 *   `zsn` (throw zones and routes) and `gsn` (run gaps).
 * Each is an integer 2016..2100, else null (T-25-04-01).
 */
function parseSeason(params: URLSearchParams, name: string): number | null {
  const raw = params.get(name);
  if (raw == null || !/^\d{4}$/.test(raw)) return null;
  const n = Number(raw);
  return Number.isInteger(n) && n >= 2016 && n <= 2100 ? n : null;
}

export const parseZsn = (params: URLSearchParams): number | null => parseSeason(params, 'zsn');
export const parseGsn = (params: URLSearchParams): number | null => parseSeason(params, 'gsn');

type SetParams = (next: URLSearchParams, opts: { replace: true }) => void;

/**
 * Writes the param only when the result differs (order-insensitive). Call from an event
 * handler, never from an effect: an effect that writes a param it also reads causes the
 * 711b443 URL-replace loop.
 */
function writeSeason(params: URLSearchParams, setParams: SetParams, name: string, year: number): void {
  const next = new URLSearchParams(params);
  next.set(name, String(year));
  if (sameParams(Object.fromEntries(next), params)) return;
  setParams(next, { replace: true });
}

export const writeZsn = (params: URLSearchParams, setParams: SetParams, year: number): void =>
  writeSeason(params, setParams, 'zsn', year);
export const writeGsn = (params: URLSearchParams, setParams: SetParams, year: number): void =>
  writeSeason(params, setParams, 'gsn', year);
