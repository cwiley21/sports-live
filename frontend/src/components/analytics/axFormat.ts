// One shared number formatter for every analytics surface (UI-SPEC Typography).
// A true zero renders 0.00; null/undefined/NaN returns '' and callers must skip rendering.

export type AxFormat = 'epa' | 'rate' | 'cpoe' | 'yd' | 'decimal' | 'sec' | 'yd_att' | string;

const isNum = (v: number | null | undefined): v is number =>
  typeof v === 'number' && Number.isFinite(v);

const signedAscii = (v: number, digits: number): string => {
  const fixed = Math.abs(v).toFixed(digits);
  // A value that rounds to zero is a true zero: no sign.
  if (Number(fixed) === 0) return (0).toFixed(digits);
  return `${v < 0 ? '-' : '+'}${fixed}`;
};

/** The API sends every `rate` metric as a fraction (0.473 = 47.3%), values and deltas alike. */
const toPercent = (v: number): number => v * 100;

export function formatValue(value: number | null | undefined, format: AxFormat): string {
  if (!isNum(value)) return '';
  switch (format) {
    case 'epa':
      return signedAscii(value, 2);
    case 'rate':
      return `${toPercent(value).toFixed(1)}%`;
    case 'cpoe':
      return `${signedAscii(value, 1)} pts`;
    case 'yd':
      return `${value.toFixed(1)} yd`;
    case 'sec':
      return `${value.toFixed(2)} s`;
    case 'yd_att':
      return `${signedAscii(value, 1)} yd/att`;
    case 'per_game':
    case 'decimal1':
      return value.toFixed(1);
    case 'sec1':
      return `${value.toFixed(1)} s`;
    case 'share':
      return `${toPercent(value).toFixed(1)}%`;
    case 'pts':
      return `${signedAscii(value, 1)} pts`;
    // NBA (Phase 14): additive cases.
    case 'rating':
    case 'pace':
      return value.toFixed(1);
    case 'net':
      return `${signedAscii(value, 1)} pts`;
    case 'decimal':
    default:
      return value.toFixed(2);
  }
}

/** Signed difference in the metric's own format, without a unit suffix for compact chips. */
export function formatDelta(delta: number | null | undefined, format: AxFormat): string {
  if (!isNum(delta)) return '';
  switch (format) {
    case 'rate':
      return `${signedAscii(toPercent(delta), 1)}%`;
    case 'cpoe':
      return `${signedAscii(delta, 1)} pts`;
    case 'yd':
    case 'yd_att':
      return `${signedAscii(delta, 1)} yd`;
    case 'sec':
      return `${signedAscii(delta, 2)} s`;
    case 'per_game':
    case 'decimal1':
      return signedAscii(delta, 1);
    case 'sec1':
      return `${signedAscii(delta, 1)} s`;
    case 'share':
      return `${signedAscii(toPercent(delta), 1)} pts`;
    case 'pts':
      return `${signedAscii(delta, 1)} pts`;
    // NBA (Phase 14): additive cases.
    case 'rating':
    case 'net':
      return `${signedAscii(delta, 1)} pts`;
    case 'pace':
      return signedAscii(delta, 1);
    default:
      return signedAscii(delta, 2);
  }
}

/** 1 -> 1st, 2 -> 2nd, 11 -> 11th, 92 -> 92nd. */
export function ordinal(n: number | null | undefined): string {
  if (!isNum(n)) return '';
  const i = Math.round(n);
  const mod100 = i % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${i}th`;
  switch (i % 10) {
    case 1:
      return `${i}st`;
    case 2:
      return `${i}nd`;
    case 3:
      return `${i}rd`;
    default:
      return `${i}th`;
  }
}

const SINGULAR: Record<string, string> = {
  dropbacks: 'dropback',
  rushes: 'rush',
  targets: 'target',
  receptions: 'reception',
  attempts: 'attempt',
  carries: 'carry',
  plays: 'play',
  games: 'game',
  decisions: 'decision',
  trips: 'trip',
  // NBA (Phase 14)
  possessions: 'possession',
  shots: 'shot',
  minutes: 'minute',
};

/** D-08 sample line: `n=48 dropbacks`; singular at 1. Returns '' without a count. */
export function sampleLine(n: number | null | undefined, nUnit?: string | null): string {
  if (!isNum(n)) return '';
  const unit = nUnit ?? '';
  const word = n === 1 ? (SINGULAR[unit] ?? unit) : unit;
  return word ? `n=${n} ${word}` : `n=${n}`;
}

/** `8th of 32` or '' when rank is missing; `3rd highest of 32` for highest_first metrics. */
export function rankLine(
  rank: number | null | undefined,
  of: number | null | undefined,
  rankOrder?: 'best_first' | 'highest_first',
): string {
  if (!isNum(rank)) return '';
  const base = rankOrder === 'highest_first' ? `${ordinal(rank)} highest` : ordinal(rank);
  return isNum(of) ? `${base} of ${of}` : base;
}

/** Explicit plus for positives, real minus (U+2212) for negatives; a rounded zero has no sign. */
export function signed(v: number, digits: number): string {
  if (!isNum(v)) return '';
  const fixed = Math.abs(v).toFixed(digits);
  if (Number(fixed) === 0) return (0).toFixed(digits);
  return `${v < 0 ? '−' : '+'}${fixed}`;
}

/** "3rd of 32", or '' without a rank. */
export function rankOfText(rank: number | null | undefined, total: number | null | undefined): string {
  if (!isNum(rank)) return '';
  return isNum(total) ? `${ordinal(rank)} of ${total}` : ordinal(rank);
}

/** "+0.12 · 3rd of 32"; the value alone when the rank is null. */
export function valueWithRank(
  valueText: string,
  rank: number | null | undefined,
  total: number | null | undefined,
): string {
  const r = rankOfText(rank, total);
  return r ? `${valueText} · ${r}` : valueText;
}
