// Shot-density engine (dev-only, ADV-02). Pure, no React. Wraps d3-contour's contourDensity.
// Never exported from viz/index.ts; only pages/dev and DensityPlot may import it (devOnlyImports test).
//
// Units: d3 works on a grid. We use unitsPerFt grid units per court foot and translate court
// coordinates into a non-negative frame (d3 has no extent option). Output is converted back to feet.
//
// Verified normalization (see the "integral" test): the contour value is the weighted shot count per
// SQUARE GRID UNIT, i.e. the integral of the value over grid area equals the total weight of points.
// So shots per square foot = value * unitsPerFt^2 (K squared = 4). Everything this module returns
// (bands[].value, peak) is already converted to shots per square foot.
import { contourDensity, type ContourMultiPolygon } from 'd3-contour'
import { COURT_BOUNDS } from '../surfaces/courtGeometry'
import { prepareScatter } from './scatter'

export const DENSITY_CONFIG = {
  /** Gaussian kernel bandwidth in court feet. Explicit so results do not depend on d3 defaults. */
  bandwidthFt: 2.5,
  /** Grid units per court foot (K). */
  unitsPerFt: 2,
  /** d3 cellSize in grid units (must be a power of two). 1 unit = 0.5 ft. */
  cellUnits: 1,
  /** Extent padding in feet (about 3 bandwidths) so edge shots are not truncated; clipped visually. */
  padFt: 7.5,
  /** Band thresholds as fractions of the peak. Fixed so panels share one meaning. */
  fractions: [0.1, 0.25, 0.4, 0.6, 0.8] as readonly number[],
} as const

const K = DENSITY_CONFIG.unitsPerFt
const PAD = DENSITY_CONFIG.padFt
const COURT_W = COURT_BOUNDS.xmax - COURT_BOUNDS.xmin
const COURT_L = COURT_BOUNDS.ymax - COURT_BOUNDS.ymin
const SIZE: [number, number] = [Math.ceil((COURT_W + 2 * PAD) * K), Math.ceil((COURT_L + 2 * PAD) * K)]

export interface DensityPoint { x: number; y: number }
export interface DensityBand { threshold: number; value: number; path: string }
export interface DensityResult {
  bands: DensityBand[]
  /** Peak density in shots per square foot (weighted). 0 when there is nothing to plot. */
  peak: number
  valid: number
  dropped: number
}
export interface DensityOptions {
  weights?: readonly number[]
  mode: 'absolute' | 'normalized'
  /** Shared peak (shots per sq ft) for absolute mode across comparison panels. Falls back to own peak. */
  peak?: number
}

interface Prepared { x: number; y: number; w: number }

function prepare(points: readonly DensityPoint[], weights?: readonly number[]): { kept: Prepared[]; dropped: number } {
  const items = points.map((p, i) => ({ x: p.x, y: p.y, w: weights ? weights[i] : 1 }))
  const { kept, dropped } = prepareScatter(items, COURT_BOUNDS)
  const good = kept.filter((p) => Number.isFinite(p.w) && p.w > 0)
  return { kept: good, dropped: dropped + (kept.length - good.length) }
}

function estimator(kept: Prepared[]) {
  return contourDensity<Prepared>()
    .x((p) => (p.x - COURT_BOUNDS.xmin + PAD) * K)
    .y((p) => (p.y + PAD) * K)
    .weight((p) => p.w)
    .size(SIZE)
    .cellSize(DENSITY_CONFIG.cellUnits)
    .bandwidth(DENSITY_CONFIG.bandwidthFt * K)
    .contours(kept)
}

/** Grid frame to court feet. */
const toFeet = (X: number, Y: number): [number, number] => [X / K - PAD + COURT_BOUNDS.xmin, Y / K - PAD]

/** MultiPolygon to an SVG path in court feet (M/L/Z per ring; draw with fill-rule evenodd). */
export function multiPolygonToPath(
  geometry: Pick<ContourMultiPolygon, 'coordinates'>,
  convert: (x: number, y: number) => [number, number] = toFeet,
): string {
  const out: string[] = []
  for (const poly of geometry.coordinates) {
    for (const ring of poly) {
      ring.forEach((pt, i) => {
        const [x, y] = convert(pt[0], pt[1])
        out.push(`${i === 0 ? 'M' : 'L'}${x.toFixed(2)} ${y.toFixed(2)}`)
      })
      out.push('Z')
    }
  }
  return out.join('')
}

/** Peak density (shots per sq ft) of a set, for sharing across comparison panels. */
export function peakDensity(points: readonly DensityPoint[], weights?: readonly number[]): number {
  const { kept } = prepare(points, weights)
  if (kept.length === 0) return 0
  return estimator(kept).max * K * K
}

export function computeDensity(points: readonly DensityPoint[], options: DensityOptions): DensityResult {
  const { kept, dropped } = prepare(points, options.weights)
  if (kept.length === 0) return { bands: [], peak: 0, valid: 0, dropped }
  const contour = estimator(kept)
  const own = contour.max * K * K
  if (!(own > 0) || !Number.isFinite(own)) return { bands: [], peak: 0, valid: kept.length, dropped }
  const ref = options.mode === 'absolute' && options.peak != null && options.peak > 0 ? options.peak : own
  const bands = DENSITY_CONFIG.fractions.map((f): DensityBand => {
    const value = f * ref
    return { threshold: f, value, path: multiPolygonToPath(contour(value / (K * K))) }
  })
  return { bands, peak: own, valid: kept.length, dropped }
}
