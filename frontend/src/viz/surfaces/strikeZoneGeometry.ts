// Strike-zone geometry (illustrative fixture, not MLB tracking data).
// Frame: feet, x from plate center (catcher's view, +x to the catcher's right), world y is the
// height z above ground. The zone bounds are an absolute-height illustrative fixture: real zones
// vary per batter. No park-specific or data-derived values live here.
import type { Bounds } from '../core/types'

export const STRIKEZONE_PROVENANCE = 'illustrative'

export const PLATE_WIDTH_FT = 17 / 12
const HALF = PLATE_WIDTH_FT / 2

/** Strike zone box: plate-width wide, 1.5 to 3.5 ft above ground. */
export const ZONE_BOX = { xmin: -HALF, xmax: HALF, zmin: 1.5, zmax: 3.5 } as const

/** Drawn extent (world y is height z). */
export const STRIKEZONE_BOUNDS: Bounds = { xmin: -1.75, xmax: 1.75, ymin: -0.5, ymax: 4.75 }
export const STRIKEZONE_UNITS_PER_FT = 100
export const STRIKEZONE_VIEWBOX = {
  width: (STRIKEZONE_BOUNDS.xmax - STRIKEZONE_BOUNDS.xmin) * STRIKEZONE_UNITS_PER_FT,
  height: (STRIKEZONE_BOUNDS.ymax - STRIKEZONE_BOUNDS.ymin) * STRIKEZONE_UNITS_PER_FT,
}

/** Home plate as a five-sided shape in the strip z -0.5..0 (top edge at z 0, apex down). */
export function platePolygon(): Array<[number, number]> {
  return [[-HALF, 0], [HALF, 0], [HALF, -0.25], [0, -0.5], [-HALF, -0.25]]
}

export interface GridLine { x1: number; y1: number; x2: number; y2: number }

/** Interior 3 x 3 grid: 2 vertical and 2 horizontal lines at thirds of the box. */
export function zoneGridLines(): GridLine[] {
  const { xmin, xmax, zmin, zmax } = ZONE_BOX
  const lines: GridLine[] = []
  for (const k of [1, 2]) {
    const x = xmin + ((xmax - xmin) * k) / 3
    lines.push({ x1: x, y1: zmin, x2: x, y2: zmax })
  }
  for (const k of [1, 2]) {
    const z = zmin + ((zmax - zmin) * k) / 3
    lines.push({ x1: xmin, y1: z, x2: xmax, y2: z })
  }
  return lines
}
