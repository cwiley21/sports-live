// Baseball diamond geometry (illustrative fixture, not MLB tracking data).
// Frame: feet, home plate at the origin, +y toward center field, +x toward first base.
// No park-specific fence exists: grass runs to the viewport edge.
import type { Bounds } from '../core/types'

export const DIAMOND_PROVENANCE = 'illustrative'

export const BASE_DISTANCE_FT = 90
const DIAG = BASE_DISTANCE_FT / Math.SQRT2

export const HOME = { x: 0, y: 0 } as const
export const BASES = {
  first: { x: DIAG, y: DIAG },
  second: { x: 0, y: BASE_DISTANCE_FT * Math.SQRT2 },
  third: { x: -DIAG, y: DIAG },
} as const

export const BASE_SIZE_FT = 1.25
export const PLATE_WIDTH_FT = 17 / 12
export const MOUND = { x: 0, y: 60.5, dirtRadius: 9 } as const
export const INFIELD_DIRT_RADIUS_FT = 95
export const HOME_DIRT_RADIUS_FT = 13
export const FOUL_LINE_FT = 200
export const GRASS_INSET_FT = 3
/** Width of the dirt base paths: twice the grass inset. */
export const BASE_PATH_WIDTH_FT = GRASS_INSET_FT * 2

export const DIAMOND_BOUNDS: Bounds = { xmin: -110, xmax: 110, ymin: -15, ymax: 165 }
export const DIAMOND_UNITS_PER_FT = 2
export const DIAMOND_VIEWBOX = {
  width: (DIAMOND_BOUNDS.xmax - DIAMOND_BOUNDS.xmin) * DIAMOND_UNITS_PER_FT,
  height: (DIAMOND_BOUNDS.ymax - DIAMOND_BOUNDS.ymin) * DIAMOND_UNITS_PER_FT,
}

type Pt = { x: number; y: number }
type Seg = { x1: number; y1: number; x2: number; y2: number }

/**
 * Foul lines from home along 45 degrees, 200 ft long. They deliberately run past DIAMOND_BOUNDS
 * (x = 141 ft vs the +-110 ft view): the viewBox clips them so they read as lines to the outfield edge.
 */
export function foulLines(): Seg[] {
  const d = FOUL_LINE_FT / Math.SQRT2
  return [
    { x1: 0, y1: 0, x2: d, y2: d },
    { x1: 0, y1: 0, x2: -d, y2: d },
  ]
}

/** Base path segments home -> first -> second -> third -> home. */
export function basePathSegments(): Seg[] {
  const ring: Pt[] = basePolygon()
  return ring.map((a, i) => {
    const b = ring[(i + 1) % ring.length]
    return { x1: a.x, y1: a.y, x2: b.x, y2: b.y }
  })
}

/** The base-path diamond (home, first, second, third). */
export function basePolygon(): Pt[] {
  return [HOME, BASES.first, BASES.second, BASES.third].map((p) => ({ x: p.x, y: p.y }))
}

/** Grass infield: the base diamond inset GRASS_INSET_FT (perpendicular) from each path edge. */
export function grassInfieldPolygon(): Pt[] {
  const halfDiag = (BASE_DISTANCE_FT - 2 * GRASS_INSET_FT) / Math.SQRT2
  return [
    { x: 0, y: DIAG - halfDiag },
    { x: halfDiag, y: DIAG },
    { x: 0, y: DIAG + halfDiag },
    { x: -halfDiag, y: DIAG },
  ]
}

/** Foul-line wedge used to clip the infield dirt circle (extends well past the view). */
export function foulWedgePolygon(): Pt[] {
  const far = 400
  return [{ x: 0, y: 0 }, { x: far, y: far }, { x: -far, y: far }]
}

/** Infield dirt circle about the mound (clipped to the wedge when drawn). */
export const INFIELD_DIRT_CIRCLE = { cx: MOUND.x, cy: MOUND.y, r: INFIELD_DIRT_RADIUS_FT } as const
export const HOME_DIRT_CIRCLE = { cx: 0, cy: 0, r: HOME_DIRT_RADIUS_FT } as const

/** Corners of a base square (45 degrees to the axes, edges along the base paths). */
export function baseSquareCorners(center: Pt, size = BASE_SIZE_FT): Pt[] {
  const d = size / Math.SQRT2
  return [
    { x: center.x, y: center.y - d },
    { x: center.x + d, y: center.y },
    { x: center.x, y: center.y + d },
    { x: center.x - d, y: center.y },
  ]
}

/** Home plate polygon: flat edge toward the pitcher, apex toward the catcher. */
export function homePlateCorners(): Pt[] {
  const h = PLATE_WIDTH_FT / 2
  return [
    { x: -h, y: h / 2 },
    { x: h, y: h / 2 },
    { x: h, y: -h / 2 },
    { x: 0, y: -h },
    { x: -h, y: -h / 2 },
  ]
}
