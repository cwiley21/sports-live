// Fixed geometry templates for the NFL field views (throw zones, run gaps, route tree).
// Everything here is a constant: nothing is derived from data, so a shape can never be altered
// by an API value. World coordinates follow passRushTemplate.ts: x across the field,
// y downfield, line of scrimmage at LOS_Y. "local" values are yards from the field center
// (lateral) and from the LOS (depth, downfield positive).
import type { Point } from '../core/types'
import { FIELD_WIDTH_YD, HASH_LEFT_X, HASH_RIGHT_X, type FieldViewport } from '../surfaces/footballGeometry'

const LOS_Y = 60
const CENTER_X = FIELD_WIDTH_YD / 2

export const THROW_ZONE_VIEWPORT: FieldViewport = { kind: 'local', losY: LOS_Y, aheadYd: 40, behindYd: 6, lateralYd: 20 }
export const RUN_GAP_VIEWPORT: FieldViewport = { kind: 'local', losY: LOS_Y, aheadYd: 6, behindYd: 8, lateralYd: 20 }
export const ROUTE_TREE_VIEWPORT: FieldViewport = { kind: 'local', losY: LOS_Y, aheadYd: 25, behindYd: 2, lateralYd: 20 }

/** Local (lateral, depth) yards to world. */
export const world = (x: number, y: number): Point => ({ x: CENTER_X + x, y: LOS_Y + y })

export type DepthBandKey = 'behind_los' | 'short' | 'intermediate' | 'deep'
export interface FieldViewDepthBand { key: DepthBandKey; label: string; fromYd: number; toYd: number }

/** Four depth bands; keys mirror the backend air_yards bands. Ranges are [from, to) except Deep, which is [20, 40]. */
export const FIELD_VIEW_DEPTH_BANDS: readonly FieldViewDepthBand[] = [
  { key: 'behind_los', label: 'Behind LOS', fromYd: -6, toYd: 0 },
  { key: 'short', label: 'Short', fromYd: 0, toYd: 10 },
  { key: 'intermediate', label: 'Intermediate', fromYd: 10, toYd: 20 },
  { key: 'deep', label: 'Deep', fromYd: 20, toYd: 40 },
]

export type LaneKey = 'left' | 'middle' | 'right'
export interface FieldViewLane { key: LaneKey; label: string; fromX: number; toX: number }

const LANE_W = 40 / 3
export const FIELD_VIEW_LANES: readonly FieldViewLane[] = [
  { key: 'left', label: 'Left', fromX: -20, toX: -20 + LANE_W },
  { key: 'middle', label: 'Middle', fromX: -20 + LANE_W, toX: 20 - LANE_W },
  { key: 'right', label: 'Right', fromX: 20 - LANE_W, toX: 20 },
]

export interface ZoneRect { lane: LaneKey; band: DepthBandKey; corners: Point[] }

/** World corner points (clockwise from the near-left corner) of one lane x band cell. */
export function zoneRect(laneKey: LaneKey, bandKey: DepthBandKey): ZoneRect {
  const lane = FIELD_VIEW_LANES.find((l) => l.key === laneKey)
  const band = FIELD_VIEW_DEPTH_BANDS.find((b) => b.key === bandKey)
  if (!lane || !band) throw new Error(`unknown zone ${laneKey}/${bandKey}`)
  return {
    lane: laneKey,
    band: bandKey,
    corners: [world(lane.fromX, band.fromYd), world(lane.toX, band.fromYd), world(lane.toX, band.toYd), world(lane.fromX, band.toYd)],
  }
}

export const ZONE_RECTS: readonly ZoneRect[] = FIELD_VIEW_LANES.flatMap((l) =>
  FIELD_VIEW_DEPTH_BANDS.map((b) => zoneRect(l.key, b.key)),
)

export type GapKey = 'left_end' | 'left_tackle' | 'left_guard' | 'middle' | 'right_guard' | 'right_tackle' | 'right_end'

/** The seven drawable gaps (local lateral yd, y = +1.5). Unknown and not-recorded gaps have no point. */
export const GAP_POINTS: Readonly<Record<GapKey, Point>> = {
  left_end: world(-16, 1.5),
  left_tackle: world(-9, 1.5),
  left_guard: world(-4.5, 1.5),
  middle: world(0, 1.5),
  right_guard: world(4.5, 1.5),
  right_tackle: world(9, 1.5),
  right_end: world(16, 1.5),
}
export const RUN_GAP_ORIGIN: Point = world(0, -5)

// ---- Route tree: fixed illustrative shapes. A route label only selects a template. ----
export const ROUTE_STEM: readonly Point[] = [world(0, 0), world(0, 6)]

const R = (pts: [number, number][]): readonly Point[] => [world(0, 6), ...pts.map(([x, y]) => world(x, y))]

export const GENERIC_ROUTE: readonly Point[] = R([[0, 14]])

export const ROUTE_TEMPLATES: Readonly<Record<string, readonly Point[]>> = {
  ANGLE: R([[3, 9], [-3, 11]]),
  CORNER: R([[0, 12], [7, 20]]),
  CROSS: R([[0, 8], [14, 10]]),
  'DEEP OUT': R([[0, 14], [8, 14]]),
  FLAT: R([[7, 7]]),
  GO: R([[0, 25]]),
  HITCH: R([[0, 12], [0, 10]]),
  'HITCH/CURL': R([[0, 14], [-1.5, 11]]),
  IN: R([[0, 12], [-8, 12]]),
  'IN/DIG': R([[0, 14], [-9, 14]]),
  OUT: R([[0, 11], [8, 11]]),
  POST: R([[0, 12], [-6, 22]]),
  'QUICK OUT': R([[0, 8], [6, 8]]),
  SCREEN: R([[6, 4]]),
  'SHALLOW CROSS/DRAG': R([[0, 7], [-14, 8]]),
  SLANT: R([[-6, 11]]),
  SWING: R([[8, 3]]),
  'TEXAS/ANGLE': R([[4, 8], [-2, 12]]),
  WHEEL: R([[7, 8], [8, 22]]),
}

/** Template for a route label by exact key; anything else (including 'unknown') gets the generic branch. */
export function routeTemplateFor(label: string | null | undefined): readonly Point[] {
  if (typeof label === 'string' && Object.prototype.hasOwnProperty.call(ROUTE_TEMPLATES, label)) return ROUTE_TEMPLATES[label]
  return GENERIC_ROUTE
}

export type Hash = 'L' | 'M' | 'R'

/** World x of the ball spot for a hash mark; M and missing use field center. */
export function ballSpotX(hash: Hash | null | undefined): number {
  if (hash === 'L') return HASH_LEFT_X
  if (hash === 'R') return HASH_RIGHT_X
  return CENTER_X
}

/** Lateral yards from field center for a world x. */
export const localLateral = (x: number): number => x - CENTER_X
