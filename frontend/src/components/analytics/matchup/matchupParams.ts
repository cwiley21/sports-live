import { sameParams, withSection } from '../public/publicShared';
import { parseCov, parseCsn, type CoverageSeasonParam } from '../passRush/coverageParam';

/** URL keys owned by the Matchups tab. `mseason` (not `season`) because the slate view owns `season`. */
export const MATCHUP_KEYS = ['defense', 'offense', 'qb', 'by', 'mseason', 'mcov', 'mcsn'] as const;
export type MatchupKey = (typeof MATCHUP_KEYS)[number];

export interface MatchupParams {
  defense: string | null;
  offense: string | null;
  qb: string | null;
  by: 'team' | 'qb';
  mseason: number | null;
  /** Coverage tab: 'all' by default or a validated coverage id. */
  mcov: string;
  /** Coverage season: null (latest), 'total' or a year. */
  mcsn: CoverageSeasonParam;
}

const digits = (raw: string | null, max: number): string | null =>
  raw != null && /^[0-9]+$/.test(raw) && raw.length <= max ? raw : null;

/** Parse the Matchups picks. Invalid values become null (T-23-09); never throws. */
export function parseMatchupParams(params: URLSearchParams): MatchupParams {
  const seasonRaw = params.get('mseason');
  let mseason: number | null = null;
  if (seasonRaw != null && /^[0-9]{4}$/.test(seasonRaw)) {
    const n = Number(seasonRaw);
    if (n >= 2016 && n <= 2100) mseason = n;
  }
  return {
    defense: digits(params.get('defense'), 6),
    offense: digits(params.get('offense'), 6),
    qb: digits(params.get('qb'), 12),
    by: params.get('by') === 'qb' ? 'qb' : 'team',
    mseason,
    mcov: parseCov(params, 'mcov'),
    mcsn: parseCsn(params, 'mcsn'),
  };
}

export type MatchupPatch = Partial<Record<MatchupKey, string | null>>;

/**
 * The next whole param set for a Matchups write: current params plus the patch, null entries
 * dropped, by/offense/qb kept exclusive, and `section` carried through withSection (the 711b443
 * rule). Callers write only when `!sameParams(next, params)`, from an event handler.
 */
export function buildMatchupSearch(patch: MatchupPatch, params: URLSearchParams): Record<string, string> {
  const merged = new URLSearchParams(params);
  for (const [k, v] of Object.entries(patch)) {
    if (v == null) merged.delete(k);
    else merged.set(k, v);
  }
  const by = merged.get('by') === 'qb' ? 'qb' : 'team';
  if (by === 'team') {
    merged.delete('qb');
    merged.delete('by');
  } else {
    merged.delete('offense');
  }
  const base: Record<string, string> = { section: 'matchup' };
  merged.forEach((v, k) => {
    if (k !== 'section') base[k] = v;
  });
  return withSection(base, params);
}

export { sameParams };
