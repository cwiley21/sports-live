import { describe, it, expect } from 'vitest'
import { benchmarkEvents } from './benchmarkFixtures'
import { COURT_BOUNDS } from '../viz/surfaces/courtGeometry'

describe('benchmarkEvents', () => {
  it.each([100, 1000, 10000])('returns exactly %i shots inside the court', (n) => {
    const a = benchmarkEvents(n, 1)
    expect(a).toHaveLength(n)
    for (const s of a) {
      expect(s.x).toBeGreaterThanOrEqual(COURT_BOUNDS.xmin)
      expect(s.x).toBeLessThanOrEqual(COURT_BOUNDS.xmax)
      expect(s.y).toBeGreaterThanOrEqual(COURT_BOUNDS.ymin)
      expect(s.y).toBeLessThanOrEqual(COURT_BOUNDS.ymax)
    }
  })
  it('is deterministic and a second seed differs', () => {
    expect(benchmarkEvents(1000, 1)).toEqual(benchmarkEvents(1000, 1))
    const b = benchmarkEvents(1000, 2)
    expect(b).toHaveLength(1000)
    expect(b).not.toEqual(benchmarkEvents(1000, 1))
  })
  it('is clustered, not uniform', () => {
    const a = benchmarkEvents(1000, 1)
    const nearRim = a.filter((s) => Math.hypot(s.x, s.y - 5.25) < 7).length
    expect(nearRim).toBeGreaterThan(300)
  })
})
