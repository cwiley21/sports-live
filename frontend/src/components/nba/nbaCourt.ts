// NBA half-court geometry (Phase 14, plan 16). Everything here is in FEET with the basket centre at
// (0, 0), y growing toward the half-court line, which is the same frame stats.nba.com uses once its
// LOC_X / LOC_Y (tenths of feet) are divided by 10. Plan 14-09 measured that convention on real
// shots: basket at (0, 0), y toward half court, the Right Corner 3 sits at positive x, and the
// Restricted Area reaches at most 3.96 ft. On screen the baseline is at the top and the viewer
// looks from half court toward the basket, so SVG x = LOC_X / 10 and SVG y = LOC_Y / 10.

import type { ShotZone } from '../../api/nbaAnalytics';

export const COURT = {
  xMin: -25,
  xMax: 25,
  /** Baseline: the basket centre is 5.25 ft in front of it. */
  yMin: -5.25,
  /** Half-court line (47 ft from the baseline). */
  yMax: 41.75,
  width: 50,
  height: 47,
  /** Lane half width (a 16 ft lane). */
  laneHalf: 8,
  /** Free-throw line, measured from the basket centre (19 ft from the baseline). */
  freeThrowY: 13.75,
  freeThrowR: 6,
  restrictedR: 4,
  threeR: 23.75,
  /** The straight corner-three lines sit 22 ft either side of the basket. */
  cornerX: 22,
  rimR: 0.75,
  backboardY: -1.25,
} as const;

/** Where the straight corner line meets the arc (about 8.95 ft; the line is 14 ft from the baseline). */
const CORNER_END_Y = Math.sqrt(COURT.threeR ** 2 - COURT.cornerX ** 2);

const n = (v: number): string => Number(v.toFixed(3)).toString();

// ----------------------------------------------------------------------------- court lines

/** Each entry is one hairline path. `dashed` lines are the "behind the line" halves. */
export interface CourtLine {
  id: string;
  d: string;
  dashed?: boolean;
}

const { xMin, xMax, yMin, yMax, laneHalf, freeThrowY, freeThrowR, restrictedR, threeR, cornerX } = COURT;

export const COURT_LINES: readonly CourtLine[] = [
  // Outer boundary: baseline at the top, half-court line at the bottom.
  { id: 'outline', d: `M ${xMin} ${yMin} H ${xMax} V ${yMax} H ${xMin} Z` },
  // Lane (paint) and free-throw circle (solid half away from the basket, dashed half inside the lane).
  { id: 'lane', d: `M ${-laneHalf} ${yMin} V ${freeThrowY} H ${laneHalf} V ${yMin}` },
  { id: 'ft-solid', d: `M ${-freeThrowR} ${freeThrowY} A ${freeThrowR} ${freeThrowR} 0 0 0 ${freeThrowR} ${freeThrowY}` },
  {
    id: 'ft-dashed',
    d: `M ${-freeThrowR} ${freeThrowY} A ${freeThrowR} ${freeThrowR} 0 0 1 ${freeThrowR} ${freeThrowY}`,
    dashed: true,
  },
  // Restricted-area arc, backboard and rim.
  {
    id: 'restricted',
    d: `M ${-restrictedR} ${COURT.backboardY} V 0 A ${restrictedR} ${restrictedR} 0 0 0 ${restrictedR} 0 V ${COURT.backboardY}`,
  },
  { id: 'backboard', d: `M -3 ${COURT.backboardY} H 3` },
  {
    id: 'rim',
    d: `M ${-COURT.rimR} 0 A ${COURT.rimR} ${COURT.rimR} 0 1 0 ${COURT.rimR} 0 A ${COURT.rimR} ${COURT.rimR} 0 1 0 ${-COURT.rimR} 0 Z`,
  },
  // Three-point line: two straight corner lines joined by the 23.75 ft arc.
  {
    id: 'three',
    d: `M ${-cornerX} ${yMin} V ${n(CORNER_END_Y)} A ${threeR} ${threeR} 0 0 0 ${cornerX} ${n(CORNER_END_Y)} V ${yMin}`,
  },
  // Centre-court circle (the half of it on this half of the floor).
  { id: 'centre', d: `M -6 ${yMax} A 6 6 0 0 1 6 ${yMax}` },
];

// ----------------------------------------------------------------------------- zone paths

/** Restricted Area: a circle of radius 4 around the basket. */
export const restrictedAreaPath = (): string =>
  `M ${-restrictedR} 0 A ${restrictedR} ${restrictedR} 0 1 0 ${restrictedR} 0 A ${restrictedR} ${restrictedR} 0 1 0 ${-restrictedR} 0 Z`;

/**
 * In The Paint (Non-RA): the lane rectangle, baseline to the free-throw line. The restricted circle is
 * a second sub-path, so it is cut out with fill-rule evenodd (the circle lies wholly inside the lane).
 */
export const paintPath = (): string =>
  `M ${-laneHalf} ${yMin} H ${laneHalf} V ${freeThrowY} H ${-laneHalf} Z ${restrictedAreaPath()}`;

/** Mid-Range: inside the arc, outside the lane, between the two corner lines. */
export const midRangePath = (): string =>
  `M ${-cornerX} ${yMin} H ${-laneHalf} V ${freeThrowY} H ${laneHalf} V ${yMin} H ${cornerX} ` +
  `V ${n(CORNER_END_Y)} A ${threeR} ${threeR} 0 0 1 ${-cornerX} ${n(CORNER_END_Y)} Z`;

/** Left Corner 3: the strip beside the straight line, x in [-25, -22]. Stats.nba.com puts it at negative x. */
export const leftCornerPath = (): string =>
  `M ${xMin} ${yMin} H ${-cornerX} V ${n(CORNER_END_Y)} H ${xMin} Z`;

/** Right Corner 3: x in [22, 25] (positive LOC_X). */
export const rightCornerPath = (): string =>
  `M ${cornerX} ${yMin} H ${xMax} V ${n(CORNER_END_Y)} H ${cornerX} Z`;

/** Above the Break 3: outside the arc and beyond the corner strips, up to the half-court line. */
export const aboveBreakPath = (): string =>
  `M ${-cornerX} ${n(CORNER_END_Y)} H ${xMin} V ${yMax} H ${xMax} V ${n(CORNER_END_Y)} H ${cornerX} ` +
  `A ${threeR} ${threeR} 0 0 1 ${-cornerX} ${n(CORNER_END_Y)} Z`;

// ----------------------------------------------------------------------------- zone labels

export interface ZoneLabelSpec {
  /** Label anchor in feet (the block is centred vertically on `y`). */
  x: number;
  y: number;
  anchor: 'start' | 'middle' | 'end';
  /** Zone name split over lines so it fits inside the zone. */
  nameLines: readonly string[];
  /** Leader line from the label to a point inside a zone that is too small to hold its label. */
  leader?: { x1: number; y1: number; x2: number; y2: number };
}

export interface ZoneShape {
  /** Exact SHOT_ZONE_BASIC name the API sends. */
  zone: string;
  path: string;
  /** True when the path has a hole (cut out with fill-rule evenodd). */
  evenOdd: boolean;
  /** Geometric centre, used for the leader end point and highlight hit area. */
  centroid: { x: number; y: number };
  label: ZoneLabelSpec;
  /** Smallest dimension in feet, so narrow zones can drop to the name only on a small screen. */
  minDimFt: number;
}

/**
 * One entry per drawable zone. Backcourt is deliberately absent: it lies beyond the half-court line and
 * is listed in the zone table only.
 *
 * The two corner strips are 3 ft wide, and the Restricted Area is only 8 ft across, so their labels sit in
 * the open Mid-Range area beside the lane and are tied to the zone with a leader line.
 */
export const ZONE_SHAPES: readonly ZoneShape[] = [
  {
    zone: 'Restricted Area',
    path: restrictedAreaPath(),
    evenOdd: false,
    centroid: { x: 0, y: 0 },
    minDimFt: 8,
    label: {
      x: 9.4,
      y: 5.6,
      anchor: 'start',
      nameLines: ['Restricted area'],
      leader: { x1: 9, y1: 4.6, x2: 2.4, y2: 2.4 },
    },
  },
  {
    zone: 'In The Paint (Non-RA)',
    path: paintPath(),
    evenOdd: true,
    centroid: { x: 0, y: 9 },
    minDimFt: 16,
    label: { x: 0, y: 9.1, anchor: 'middle', nameLines: ['In the paint', '(non-RA)'] },
  },
  {
    zone: 'Mid-Range',
    path: midRangePath(),
    evenOdd: false,
    centroid: { x: -14.5, y: 9.5 },
    minDimFt: 14,
    label: { x: -14.6, y: 10.2, anchor: 'middle', nameLines: ['Mid-range'] },
  },
  {
    zone: 'Left Corner 3',
    path: leftCornerPath(),
    evenOdd: false,
    centroid: { x: -23.5, y: 1.5 },
    minDimFt: 3,
    label: {
      x: -9.4,
      y: -1.6,
      anchor: 'end',
      nameLines: ['Left corner 3'],
      leader: { x1: -9.8, y1: -2.8, x2: -23.5, y2: -2.8 },
    },
  },
  {
    zone: 'Right Corner 3',
    path: rightCornerPath(),
    evenOdd: false,
    centroid: { x: 23.5, y: 1.5 },
    minDimFt: 3,
    label: {
      x: 9.4,
      y: -1.6,
      anchor: 'start',
      nameLines: ['Right corner 3'],
      leader: { x1: 9.8, y1: -2.8, x2: 23.5, y2: -2.8 },
    },
  },
  {
    zone: 'Above the Break 3',
    path: aboveBreakPath(),
    evenOdd: false,
    centroid: { x: 0, y: 31 },
    minDimFt: 17,
    label: { x: 0, y: 31, anchor: 'middle', nameLines: ['Above the break 3'] },
  },
];

const SHAPE_BY_ZONE: ReadonlyMap<string, ZoneShape> = new Map(ZONE_SHAPES.map((s) => [s.zone, s]));

export const zoneShape = (zone: string): ZoneShape | undefined => SHAPE_BY_ZONE.get(zone);

// ----------------------------------------------------------------------------- colour mapping

/** Fill opacity from the FG-percentage-point gap: 0.12 at no gap up to 0.67 at 10 points or more. */
export function zoneOpacity(delta: number | null | undefined): number {
  const gap = typeof delta === 'number' && Number.isFinite(delta) ? Math.abs(delta) : 0;
  return 0.12 + 0.55 * Math.min(gap / 0.1, 1);
}

/** 'above' fills with the team accent, 'below' (and no league reference) with the muted tone. */
export function zoneTone(delta: number | null | undefined): 'above' | 'below' {
  return typeof delta === 'number' && Number.isFinite(delta) && delta > 0 ? 'above' : 'below';
}

// ----------------------------------------------------------------------------- takeaway helper

/** Smallest sample where a zone's gap to the league is treated as a real signal (UI-SPEC TS1). */
export const BEST_ZONE_MIN_ATTEMPTS = 20;

/**
 * TS1 best zone: the largest gap to the league among zones with at least 20 attempts, otherwise the zone
 * with the most attempts. Zones without a league reference never win on gap.
 */
export function bestShotZone(zones: readonly ShotZone[]): ShotZone | null {
  const drawn = zones.filter((z) => z.fga >= 1);
  if (drawn.length === 0) return null;
  const sampled = drawn.filter((z) => z.fga >= BEST_ZONE_MIN_ATTEMPTS && typeof z.delta === 'number');
  if (sampled.length > 0) return sampled.reduce((a, b) => ((b.delta as number) > (a.delta as number) ? b : a));
  return drawn.reduce((a, b) => (b.fga > a.fga ? b : a));
}

/** Total attempts across zones (the 2,500-point toggle guard compares against this). */
export const totalAttempts = (zones: readonly ShotZone[]): number =>
  zones.reduce((sum, z) => sum + (Number.isFinite(z.fga) ? z.fga : 0), 0);
