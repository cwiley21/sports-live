import { sameParams } from '../public/publicShared';

/** `prs` URL parameter: pass-rush season. Integer 2016..2100, else null (T-23-06). */
export function parsePrs(params: URLSearchParams): number | null {
  const raw = params.get('prs');
  if (raw == null || !/^\d{4}$/.test(raw)) return null;
  const n = Number(raw);
  return Number.isInteger(n) && n >= 2016 && n <= 2100 ? n : null;
}

type SetParams = (next: URLSearchParams, opts: { replace: true }) => void;

/**
 * Writes `prs` only when the result differs (order-insensitive). Call from an event
 * handler, never from an effect (the 711b443 URL-replace loop rule).
 */
export function writePrs(params: URLSearchParams, setParams: SetParams, year: number): void {
  const next = new URLSearchParams(params);
  next.set('prs', String(year));
  if (sameParams(Object.fromEntries(next), params)) return;
  setParams(next, { replace: true });
}
