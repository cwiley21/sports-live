/** A missing number reads 'unavailable', like fmtInt and fmtPct; comparison copy belongs at the call site. */
export const fmtNum = (v: number | null | undefined, digits = 3, signed = false): string => {
  if (typeof v !== 'number' || !Number.isFinite(v)) return 'unavailable';
  const s = v.toFixed(digits);
  return signed && v > 0 ? `+${s}` : s;
};

export const fmtInt = (v: number | null | undefined): string =>
  typeof v === 'number' && Number.isFinite(v) ? v.toLocaleString() : 'unavailable';

export const fmtPct = (v: number | null | undefined, digits = 1): string =>
  typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(digits)}%` : 'unavailable';

/** A number with its unit, or 'unavailable' with no unit. */
export const fmtUnit = (v: number | null | undefined, digits: number, unit: string, signed = false): string =>
  typeof v === 'number' && Number.isFinite(v) ? `${fmtNum(v, digits, signed)} ${unit}` : 'unavailable';

export const fmtCi = (ci: number[] | null | undefined, digits = 3, signed = false, unit = ''): string =>
  Array.isArray(ci) && ci.length === 2 && ci.every((x) => typeof x === 'number' && Number.isFinite(x))
    ? `95% interval ${fmtNum(ci[0], digits, signed)} to ${fmtNum(ci[1], digits, signed)}${unit}`
    : '95% interval unavailable';
