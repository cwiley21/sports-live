// Hex view model for the NBA shot chart. Pure, no React. It only composes the viz functions: binning,
// rounding and rates live in viz/plots (the sharedPlots source scan enforces that). fgPct comes from the bins.

import type { ShotPoint, ShotZone } from '../../api/nbaAnalytics';
import { COURT, NBA_SMALL_SAMPLE, annotateHexZones, hexbin, prepareNbaShots, sharedMaxShots } from '../../viz';
import type { AnnotatedHexBin } from '../../viz';
import { formatValue } from '../analytics/axFormat';
import { formatPts, isLevelPts } from './nbaFormat';

export interface HexRow {
  key: string;
  /** '{zone}, {distance} ft' */
  area: string;
  zone: string | null;
  shots: number;
  made: number;
  fgPct: number | null;
  /** League FG% of the zone (fraction) or null. */
  leaguePct: number | null;
  /** Percentage points, unrounded. */
  deltaPts: number | null;
  small: boolean;
}

export interface HexViewModel {
  bins: AnnotatedHexBin[];
  nmax: number;
  drawn: number;
  dropped: number;
  rows: HexRow[];
}

export function buildHexView(
  zones: readonly ShotZone[],
  points: readonly ShotPoint[] | null | undefined,
  sizeMax?: number,
): HexViewModel {
  const prepared = prepareNbaShots(points);
  const binned = hexbin(prepared.drawn);
  const league = new Map<string, number | null>(zones.map((z) => [z.zone, z.league_pct]));
  const bins = annotateHexZones(binned.bins, league);
  const nmax = typeof sizeMax === 'number' && sizeMax > 0 ? sizeMax : sharedMaxShots(bins);
  const rows: HexRow[] = bins
    .map((b) => ({
      key: b.key,
      area: `${b.zone ?? 'Court'}, ${Math.round(Math.hypot(b.center.x, b.center.y - COURT.hoopY))} ft`,
      zone: b.zone,
      shots: b.fga,
      made: b.made,
      fgPct: b.fgPct,
      leaguePct: b.leaguePct,
      deltaPts: b.deltaPts,
      small: b.small,
    }))
    .sort((a, b) => b.shots - a.shots || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
  return { bins, nmax, drawn: prepared.drawn.length, dropped: prepared.dropped + binned.dropped, rows };
}

/** Readout prompt shown when nothing is active. */
export const HEX_PROMPT = 'Focus or tap a table row or hex to see its shots and FG% against league (zone).';

/** Value text for a row: '▲ +3.1 pts vs league (zone)', level text, or the no-league text. */
export function hexValueLine(row: HexRow): string {
  const pts = formatPts(row.deltaPts);
  if (pts === null) return 'vs league (zone): —';
  return isLevelPts(row.deltaPts) ? pts : `${pts} vs league (zone)`;
}

/** The readout lines for one hex: value, area, zone, and for small samples the sample line. */
export function readoutFor(row: HexRow): string[] {
  const lines = [
    hexValueLine(row),
    `${row.area}. ${row.made} of ${row.shots} made, ${formatValue(row.fgPct, 'rate')}.`,
    row.leaguePct === null || row.zone === null
      ? 'No league figure for this zone.'
      : `Zone: ${row.zone}. League FG% for this zone, shared by every hex in it.`,
  ];
  if (row.small) {
    lines.push(`Small sample: ${row.shots} shots. Fewer than ${NBA_SMALL_SAMPLE} shots, so this rate is unstable.`);
  }
  return lines;
}
