// NBA shot chart adapter. Pure functions, no React. It replaces the old per-component court module
// and the shot-point handling in NbaShotChart.tsx.
//
// Source frame: the API sends shots in tenths of feet, basket at (0, 0), +x toward the right corner,
// +y toward half court (tests/test_nba_shot_geometry.py documents this). The canonical viz frame is feet
// with the baseline at y = 0, so the conversion in sourceToCourt is the one and only place coordinates
// change units or origin. Zone rates come only from the shared plots module, never from this file.

import type { ShotPoint, ShotZone } from '../../api/nbaAnalytics'
import { COURT, COURT_BOUNDS, COURT_ZONE_REGIONS } from '../surfaces/courtGeometry'
import { aggregateZones, assignZones, fromGroupedZones } from '../plots/zones'
import type { ZoneStat } from '../plots/zones'
import { prepareScatter } from '../plots/scatter'

/** Last-resort cap on drawn points (the server already limits them). Applied before any other work. */
export const MAX_DRAWN_POINTS = 2500
/** Smallest sample where a zone's gap to the league is treated as a real signal. */
export const BEST_ZONE_MIN_ATTEMPTS = 20
/**
 * The sample size below which the plot flags a zone as small (italic value). Independent of
 * BEST_ZONE_MIN_ATTEMPTS: the two policies currently share the value 20 but may change separately.
 */
export const NBA_SMALL_SAMPLE = 20
/** Distance from the baseline to the basket centre, in feet (the single conversion constant). */
export const HOOP_FROM_BASELINE_FT = COURT.hoopY

export interface CourtShot {
  x: number
  y: number
  made: boolean
}

/** Source tenths of feet (basket at the origin) to canonical court feet. */
export function sourceToCourt(locX: number, locY: number): { x: number; y: number } {
  return { x: locX / 10, y: locY / 10 + HOOP_FROM_BASELINE_FT }
}

export interface PreparedNbaShots {
  makes: CourtShot[]
  misses: CourtShot[]
  /** All kept shots in source order. */
  drawn: CourtShot[]
  /**
   * Shots dropped as missing, non-finite or outside the half court (not counting those beyond the cap).
   * Deliberately not shown in the UI: the table above the chart lists every zone, and the sr-only label
   * reports the drawn count only.
   */
  dropped: number
}

export function prepareNbaShots(points: readonly ShotPoint[] | null | undefined): PreparedNbaShots {
  const capped = (points ?? []).slice(0, MAX_DRAWN_POINTS)
  // JSON can carry null where the type says number. Number(null) is 0 (the basket), so reject missing or
  // non-finite coordinates and a missing `made` BEFORE the unit conversion instead of coercing them.
  const usable = capped.filter(
    (p) =>
      p != null &&
      typeof p.x === 'number' && Number.isFinite(p.x) &&
      typeof p.y === 'number' && Number.isFinite(p.y) &&
      p.made != null,
  )
  const invalid = capped.length - usable.length
  const converted: CourtShot[] = usable.map((p) => ({ ...sourceToCourt(p.x, p.y), made: !!p.made }))
  const scattered = prepareScatter(converted, COURT_BOUNDS)
  const kept = scattered.kept
  const dropped = scattered.dropped + invalid
  const makes: CourtShot[] = []
  const misses: CourtShot[] = []
  for (const s of kept) (s.made ? makes : misses).push(s)
  return { makes, misses, drawn: kept, dropped }
}

// ----------------------------------------------------------------------------- colour mapping

/** Fill opacity from the FG gap: 0.12 at no gap up to 0.67 at 10 points or more. */
export function zoneOpacity(delta: number | null | undefined): number {
  const gap = typeof delta === 'number' && Number.isFinite(delta) ? Math.abs(delta) : 0
  return 0.12 + 0.55 * Math.min(gap / 0.1, 1)
}

/** 'above' only for a finite positive gap; everything else is 'below'. */
export function zoneTone(delta: number | null | undefined): 'above' | 'below' {
  return typeof delta === 'number' && Number.isFinite(delta) && delta > 0 ? 'above' : 'below'
}

// ----------------------------------------------------------------------------- takeaway helpers

/**
 * Best zone: the largest gap to the league among zones with at least 20 attempts, otherwise the zone
 * with the most attempts. Zones without a league reference never win on gap.
 */
export function bestShotZone(zones: readonly ShotZone[]): ShotZone | null {
  const drawn = zones.filter((z) => z.fga >= 1)
  if (drawn.length === 0) return null
  const sampled = drawn.filter((z) => z.fga >= BEST_ZONE_MIN_ATTEMPTS && typeof z.delta === 'number' && Number.isFinite(z.delta))
  if (sampled.length > 0) return sampled.reduce((a, b) => ((b.delta as number) > (a.delta as number) ? b : a))
  return drawn.reduce((a, b) => (b.fga > a.fga ? b : a))
}

/** Total attempts across zones (the point-toggle guard compares against this). */
export const totalAttempts = (zones: readonly ShotZone[]): number =>
  zones.reduce((sum, z) => sum + (Number.isFinite(z.fga) ? z.fga : 0), 0)

// ----------------------------------------------------------------------------- zone shapes

export interface NbaZoneLabelSpec {
  /** Label anchor in canonical court feet (the block is centred vertically on y). */
  x: number
  y: number
  anchor: 'start' | 'middle' | 'end'
  nameLines: readonly string[]
  leader?: { x1: number; y1: number; x2: number; y2: number }
}

export interface NbaZoneShape {
  /** Exact SHOT_ZONE_BASIC name the API sends. */
  zone: string
  d: string
  evenOdd: boolean
  centroid: { x: number; y: number }
  /** Smallest dimension in feet; narrow zones drop to the name only on a small screen. */
  minDimFt: number
  label: NbaZoneLabelSpec
}

const regionById = (id: string) => {
  const r = COURT_ZONE_REGIONS.find((z) => z.id === id)
  if (!r) throw new Error(`Unknown court zone ${id}`)
  return r
}

const build = (
  zone: string,
  centroid: { x: number; y: number },
  minDimFt: number,
  label: NbaZoneLabelSpec,
): NbaZoneShape => {
  const r = regionById(zone)
  return { zone, d: r.path, evenOdd: r.evenOdd, centroid, minDimFt, label }
}

/** Drawable zones in display order. Backcourt is deliberately absent (table only). */
export const NBA_ZONE_SHAPES: readonly NbaZoneShape[] = [
  build('Restricted Area', { x: 0, y: HOOP_FROM_BASELINE_FT }, 8, {
    x: 9.4,
    y: 10.85,
    anchor: 'start',
    nameLines: ['Restricted', 'area'],
    leader: { x1: 9, y1: 9.85, x2: 2.4, y2: 7.65 },
  }),
  build('In The Paint (Non-RA)', { x: 0, y: 14.25 }, 16, {
    x: 0,
    y: 14.35,
    anchor: 'middle',
    nameLines: ['In the paint', '(non-RA)'],
  }),
  build('Mid-Range', { x: -14.5, y: 14.75 }, 14, {
    x: -14.6,
    y: 15.45,
    anchor: 'middle',
    nameLines: ['Mid-range'],
  }),
  build('Left Corner 3', { x: -23.5, y: 6.75 }, 3, {
    x: -9.4,
    y: 3.65,
    anchor: 'end',
    nameLines: ['Left corner 3'],
    leader: { x1: -9.8, y1: 2.45, x2: -23.5, y2: 2.45 },
  }),
  build('Right Corner 3', { x: 23.5, y: 6.75 }, 3, {
    x: 9.4,
    y: 3.65,
    anchor: 'start',
    nameLines: ['Right corner 3'],
    leader: { x1: 9.8, y1: 2.45, x2: 23.5, y2: 2.45 },
  }),
  build('Above the Break 3', { x: 0, y: 36.25 }, 17, {
    x: 0,
    y: 36.25,
    anchor: 'middle',
    nameLines: ['Above the break 3'],
  }),
]

const SHAPE_BY_ZONE: ReadonlyMap<string, NbaZoneShape> = new Map(NBA_ZONE_SHAPES.map((s) => [s.zone, s]))

export const nbaZoneShape = (zone: string): NbaZoneShape | undefined => SHAPE_BY_ZONE.get(zone)

// ----------------------------------------------------------------------------- zone statistics

/** API zone rows to shared ZoneStat rows (fgm over fga, rate computed by the shared module). */
export function nbaZoneStats(zones: readonly ShotZone[]): ZoneStat[] {
  return fromGroupedZones(zones.map((z) => ({ id: z.zone, numerator: z.fgm, denominator: z.fga })))
}

/** Per-shot path: assign prepared shots to the court regions and aggregate makes over attempts. */
export function nbaShotsToZoneStats(points: readonly ShotPoint[] | null | undefined): ZoneStat[] {
  const { drawn } = prepareNbaShots(points)
  const { byZone } = assignZones(drawn, COURT_ZONE_REGIONS, (s) => s)
  return aggregateZones(
    COURT_ZONE_REGIONS.map((r) => r.id),
    byZone,
    (s) => s.made,
  )
}
