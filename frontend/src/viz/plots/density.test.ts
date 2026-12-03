import { describe, it, expect } from 'vitest'
import { contourDensity } from 'd3-contour'
import { computeDensity, peakDensity, DENSITY_CONFIG, multiPolygonToPath } from './density'

const cluster = (n: number, cx = 0, cy = 15) =>
  Array.from({ length: n }, (_, i) => ({ x: cx + Math.cos(i * 2.4) * (i % 7) * 0.4, y: cy + Math.sin(i * 2.4) * (i % 5) * 0.4 }))
const K = DENSITY_CONFIG.unitsPerFt

function ringArea(ring: number[][]): number {
  let s = 0
  for (let i = 0; i < ring.length - 1; i++) s += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
  return s / 2
}
function inRing(x: number, y: number, ring: number[][]): boolean {
  let inside = false
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i]
    const [xj, yj] = ring[j]
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside
  }
  return inside
}

describe('density normalization', () => {
  it('integral: sum of value over grid area equals total weight (K squared is the conversion)', () => {
    const pts = cluster(60)
    const w = pts.map((_, i) => 1 + (i % 3))
    const total = w.reduce((a, b) => a + b, 0)
    const est = contourDensity<{ x: number; y: number; w: number }>()
      .x((p) => (p.x + 25 + DENSITY_CONFIG.padFt) * K)
      .y((p) => (p.y + DENSITY_CONFIG.padFt) * K)
      .weight((p) => p.w)
      .size([Math.ceil((50 + 2 * DENSITY_CONFIG.padFt) * K), Math.ceil((47 + 2 * DENSITY_CONFIG.padFt) * K)])
      .cellSize(DENSITY_CONFIG.cellUnits)
      .bandwidth(DENSITY_CONFIG.bandwidthFt * K)
      .contours(pts.map((p, i) => ({ ...p, w: w[i] })))
    // Layer-cake integral: integral of f = integral over t of area{f > t}.
    const n = 300
    let mass = 0
    for (let i = 0; i < n; i++) {
      const t = ((i + 0.5) / n) * est.max
      let a = 0
      for (const poly of est(t).coordinates) for (const ring of poly) a += ringArea(ring)
      mass += Math.abs(a) * (est.max / n)
    }
    // Tolerance 3% (numerical layer-cake and grid discretization).
    expect(Math.abs(mass / total - 1)).toBeLessThan(0.03)
    // Per square foot the same peak is est.max * K^2, which is what computeDensity reports.
    expect(computeDensity(pts, { weights: w, mode: 'normalized' }).peak).toBeCloseTo(est.max * K * K, 8)
  })

  it('reads the explicit bandwidth back as 5 grid units (2.5 ft)', () => {
    const e = contourDensity().bandwidth(DENSITY_CONFIG.bandwidthFt * K)
    expect(e.bandwidth()).toBe(5)
  })
})

describe('computeDensity', () => {
  it('empty input gives no bands and no throw', () => {
    const r = computeDensity([], { mode: 'absolute' })
    expect(r).toEqual({ bands: [], peak: 0, valid: 0, dropped: 0 })
  })
  it('identical points give finite paths and a positive peak', () => {
    const r = computeDensity(Array.from({ length: 40 }, () => ({ x: 3, y: 10 })), { mode: 'normalized' })
    expect(r.peak).toBeGreaterThan(0)
    expect(r.bands).toHaveLength(5)
    for (const b of r.bands) expect(b.path).not.toMatch(/NaN|Infinity/)
    expect(r.bands[0].path.length).toBeGreaterThan(0)
  })
  it('drops and counts invalid points', () => {
    const pts = [...cluster(10), { x: NaN, y: 5 }, { x: 1, y: Infinity }, { x: 80, y: 5 }, { x: 0, y: -4 }]
    const r = computeDensity(pts, { mode: 'normalized' })
    expect(r.valid).toBe(10)
    expect(r.dropped).toBe(4)
    expect(r.valid + r.dropped).toBe(pts.length)
  })
  it('drops invalid weights', () => {
    const r = computeDensity(cluster(4), { mode: 'normalized', weights: [1, NaN, -1, 2] })
    expect(r.valid).toBe(2)
    expect(r.dropped).toBe(2)
  })
  it('weight 2 for every point doubles the peak', () => {
    const pts = cluster(30)
    const a = computeDensity(pts, { mode: 'normalized' }).peak
    const b = computeDensity(pts, { mode: 'normalized', weights: pts.map(() => 2) }).peak
    expect(b / a).toBeCloseTo(2, 6)
  })
  it('a point location lies inside a low-threshold contour (output frame check)', () => {
    const pts = [{ x: -10, y: 20 }, { x: -10.5, y: 20.5 }, { x: -9.5, y: 19.5 }]
    const r = computeDensity(pts, { mode: 'normalized' })
    const rings = r.bands[0].path.split('Z').filter(Boolean).map((s) =>
      s.split(/(?=[ML])/).map((c) => c.slice(1).split(' ').map(Number)),
    )
    expect(rings.some((ring) => inRing(-10, 20, ring))).toBe(true)
  })
  it('absolute mode uses fractions of the shared peak; normalized uses its own', () => {
    const pts = cluster(30)
    const own = computeDensity(pts, { mode: 'normalized' })
    expect(own.bands.map((b) => b.value)).toEqual(DENSITY_CONFIG.fractions.map((f) => f * own.peak))
    const abs = computeDensity(pts, { mode: 'absolute', peak: 10 })
    expect(abs.bands.map((b) => b.value)).toEqual(DENSITY_CONFIG.fractions.map((f) => f * 10))
    expect(abs.peak).toBe(own.peak)
    expect(peakDensity(pts)).toBe(own.peak)
    expect(peakDensity([])).toBe(0)
  })
  it('a shared peak above the panel peak yields empty paths without NaN', () => {
    const r = computeDensity(cluster(5), { mode: 'absolute', peak: 1e6 })
    for (const b of r.bands) expect(b.path).not.toMatch(/NaN/)
    expect(r.bands[4].path).toBe('')
  })
  it('multiPolygonToPath writes M/L/Z per ring', () => {
    const p = multiPolygonToPath({ coordinates: [[[[0, 0], [2, 0], [2, 2], [0, 0]]]] }, (x, y) => [x, y])
    expect(p).toBe('M0.00 0.00L2.00 0.00L2.00 2.00L0.00 0.00Z')
  })
})
