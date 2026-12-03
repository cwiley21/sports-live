import { describe, it, expect } from 'vitest'
import {
  hexbin,
  hexKey,
  hexCenter,
  hexVertices,
  hexRadiusFor,
  sharedMaxShots,
  annotateHexZones,
  HEX_RADIUS_FT,
  type HexBin,
} from './hexbin'
import { COURT_BOUNDS } from '../surfaces/courtGeometry'
import { NBA_SMALL_SAMPLE } from '../presets/nbaShotChart'

// Seeded LCG so tests never use Math.random.
function seeded(seed: number) {
  let s = seed
  return () => {
    s = (s * 1664525 + 1013904223) % 4294967296
    return s / 4294967296
  }
}

function samplePoints(n: number) {
  const rnd = seeded(42)
  return Array.from({ length: n }, () => ({
    x: -25 + rnd() * 50,
    y: rnd() * 47,
    made: rnd() < 0.45,
  }))
}

describe('hexbin', () => {
  it('count: bin fga sums to the valid input count', () => {
    const pts = samplePoints(500)
    const res = hexbin(pts)
    expect(res.bins.reduce((a, b) => a + b.fga, 0)).toBe(500)
    expect(res.dropped).toBe(0)
    expect(res.total).toBe(500)
  })

  it('reversed input gives the same sorted keys and counts', () => {
    const pts = samplePoints(300)
    const a = hexbin(pts)
    const b = hexbin([...pts].reverse())
    expect(b.bins.map((x) => x.key)).toEqual(a.bins.map((x) => x.key))
    expect(b.bins.map((x) => x.fga)).toEqual(a.bins.map((x) => x.fga))
    const keys = a.bins.map((x) => x.key)
    expect(keys).toEqual([...keys].sort())
  })

  it('identical points land in one bin', () => {
    const res = hexbin(Array.from({ length: 7 }, () => ({ x: 3, y: 10, made: true })))
    expect(res.bins).toHaveLength(1)
    expect(res.bins[0].fga).toBe(7)
    expect(res.bins[0].made).toBe(7)
    expect(res.bins[0].fgPct).toBe(1)
  })

  it('a shared-edge point resolves identically every call', () => {
    // Midpoint between the centers of (0,0) and (0,1): an exact edge.
    const c0 = hexCenter(0, 0)
    const c1 = hexCenter(0, 1)
    const mid = { x: (c0.x + c1.x) / 2, y: (c0.y + c1.y) / 2 }
    const first = hexKey(mid.x, mid.y)
    for (let i = 0; i < 20; i += 1) expect(hexKey(mid.x, mid.y)).toBe(first)
    expect(['0,0', '0,1']).toContain(first)
  })

  it('drops non-finite and out-of-court points, counted, never clamped', () => {
    const pts = [
      { x: 0, y: 10, made: true },
      { x: NaN, y: 10 },
      { x: 5, y: Infinity },
      { x: 30, y: 10 },
      { x: 0, y: -1 },
      { x: 0, y: 48 },
    ]
    const res = hexbin(pts)
    expect(res.dropped).toBe(5)
    expect(res.bins.reduce((a, b) => a + b.fga, 0)).toBe(1)
    expect(res.bins.reduce((a, b) => a + b.fga, 0) + res.dropped).toBe(pts.length)
  })

  it('empty input gives no bins', () => {
    expect(hexbin([])).toEqual({ bins: [], dropped: 0, total: 0 })
  })

  it('made counts only made === true; made <= fga; no empty bins', () => {
    const pts = [
      { x: 0, y: 6, made: true },
      { x: 0, y: 6, made: false },
      { x: 0, y: 6 },
    ]
    const res = hexbin(pts)
    expect(res.bins).toHaveLength(1)
    expect(res.bins[0].made).toBe(1)
    expect(res.bins[0].fgPct).toBeCloseTo(1 / 3, 12)
    for (const b of hexbin(samplePoints(400)).bins) {
      expect(b.fga).toBeGreaterThan(0)
      expect(b.made).toBeLessThanOrEqual(b.fga)
      expect(b.fgPct).toBe(b.made / b.fga)
    }
  })

  it('hexCenter round-trips through the key function', () => {
    for (let q = -8; q <= 8; q += 1) {
      for (let r = -8; r <= 8; r += 1) {
        const c = hexCenter(q, r)
        expect(hexKey(c.x, c.y)).toBe(`${q},${r}`)
      }
    }
    expect(hexKey(0, 5.25)).toBe('0,0')
  })

  it('hexVertices returns six points at the radius', () => {
    const v = hexVertices({ x: 1, y: 2 }, 2)
    expect(v).toHaveLength(6)
    for (const p of v) expect(Math.hypot(p.x - 1, p.y - 2)).toBeCloseTo(2, 12)
    expect(v[0].x).toBeCloseTo(3, 12)
  })
})

describe('hex size scale', () => {
  it('HEX_RADIUS_FT is 2 and fga = nmax gives 0.95 * R', () => {
    expect(HEX_RADIUS_FT).toBe(2)
    expect(hexRadiusFor(1, 1)).toBeCloseTo(1.9, 9)
  })

  it('is monotone non-decreasing with a 0.4 floor', () => {
    let prev = 0
    for (let n = 1; n <= 100; n += 1) {
      const r = hexRadiusFor(n, 100)
      expect(r).toBeGreaterThanOrEqual(prev)
      expect(r).toBeGreaterThanOrEqual(0.4)
      prev = r
    }
    expect(hexRadiusFor(1, 10000)).toBe(0.4)
  })

  it('handles nmax = 0 and fga = 0 without NaN', () => {
    expect(hexRadiusFor(0, 10)).toBe(0.4)
    expect(hexRadiusFor(5, 0)).toBe(0.4)
    expect(Number.isNaN(hexRadiusFor(0, 0))).toBe(false)
  })

  it('sharedMaxShots is the larger maximum across lists', () => {
    const a = [{ fga: 3 }, { fga: 9 }]
    const b = [{ fga: 4 }, { fga: 12 }]
    expect(sharedMaxShots(a, b)).toBe(12)
    expect(sharedMaxShots(a)).toBe(9)
    expect(sharedMaxShots()).toBe(0)
  })
})

describe('annotateHexZones', () => {
  const bin = (q: number, r: number, fga: number, made: number): HexBin => ({
    key: `${q},${r}`,
    q,
    r,
    fga,
    made,
    fgPct: made / fga,
    center: hexCenter(q, r),
  })

  it('assigns the zone and deltaPts = (fgPct - leaguePct) * 100', () => {
    const [a] = annotateHexZones([bin(0, 0, 10, 7)], new Map([['Restricted Area', 0.6]]))
    expect(a.zone).toBe('Restricted Area')
    expect(a.leaguePct).toBe(0.6)
    expect(a.deltaPts).toBeCloseTo((0.7 - 0.6) * 100, 9)
    expect(a.small).toBe(true)
  })

  it('missing league figure gives null, never 0', () => {
    const [a] = annotateHexZones([bin(0, 0, 10, 7)], new Map())
    expect(a.leaguePct).toBeNull()
    expect(a.deltaPts).toBeNull()
    const [b] = annotateHexZones([bin(0, 0, 10, 7)], new Map([['Restricted Area', null]]))
    expect(b.leaguePct).toBeNull()
    expect(b.deltaPts).toBeNull()
  })

  it('clamps an out-of-court center into bounds and still resolves a zone', () => {
    // q = 9 gives center x = 27, outside the court.
    const b = bin(9, 0, 30, 10)
    expect(b.center.x).toBeGreaterThan(COURT_BOUNDS.xmax)
    const [a] = annotateHexZones([b], new Map())
    expect(a.zone).not.toBeNull()
    expect(a.small).toBe(b.fga < NBA_SMALL_SAMPLE)
    expect(a.small).toBe(false)
  })
})
