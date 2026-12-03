// Pure text equivalents for the NBA Points view (Phase 28, POL-01). No React.
// The Points view can draw up to 2,500 marks, so its text path is one sentence plus a per-zone table
// (bounded by the zone count), never one entry per mark. Wording is descriptive only.

import type { ShotZone } from '../../api/nbaAnalytics';
import { formatValue } from '../analytics/axFormat';

export const NOT_RECORDED = 'Not recorded';

export interface PointsSummaryArgs {
  makes: number;
  misses: number;
  /** Shots actually drawn (after the cap and the in-court filter). */
  drawn: number;
  /** Shots received before the cap. */
  total: number;
  name: string;
  season: string;
}

/** One sentence, or null when there is nothing to plot (the caller shows the empty status instead). */
export function pointsSummary({ makes, misses, drawn, total, name, season }: PointsSummaryArgs): string | null {
  if (!(makes + misses > 0)) return null;
  const cap = drawn < total ? `, showing ${drawn} of ${total} shots` : '';
  return `${name}, ${season}: ${makes} makes and ${misses} misses plotted${cap}.`;
}

export interface ZoneTableRow {
  zone: string;
  makes: string;
  attempts: string;
  fg: string;
}

const isCount = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n);

/** One row per zone, in the order given. A missing count reads "Not recorded", never 0. */
export function zoneTableRows(zones: readonly ShotZone[]): ZoneTableRow[] {
  return zones.map((z) => {
    const hasFga = isCount(z.fga);
    const hasFgm = isCount(z.fgm);
    let fg: string;
    if (!hasFga || !hasFgm) fg = NOT_RECORDED;
    else if (z.fga <= 0) fg = 'No data';
    else fg = formatValue(z.pct, 'rate') || NOT_RECORDED; // the API rate; never recomputed here
    return {
      zone: z.zone,
      makes: hasFgm ? String(z.fgm) : NOT_RECORDED,
      attempts: hasFga ? String(z.fga) : NOT_RECORDED,
      fg,
    };
  });
}
