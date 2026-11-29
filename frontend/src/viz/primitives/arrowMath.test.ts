import { describe, it, expect } from 'vitest'
import { trimSegment } from './arrowMath'

describe('trimSegment', () => {
  it('trims both ends along direction', () => {
    const r = trimSegment({ x: 0, y: 0 }, { x: 10, y: 0 }, 2, 3)!
    expect(r.a).toEqual({ x: 2, y: 0 })
    expect(r.b).toEqual({ x: 7, y: 0 })
  })
  it('works on a diagonal', () => {
    const r = trimSegment({ x: 0, y: 0 }, { x: 3, y: 4 }, 1, 1)!
    expect(r.a.x).toBeCloseTo(0.6)
    expect(r.a.y).toBeCloseTo(0.8)
    expect(r.b.x).toBeCloseTo(2.4)
    expect(r.b.y).toBeCloseTo(3.2)
  })
  it('too-short segment returns null', () => {
    expect(trimSegment({ x: 0, y: 0 }, { x: 4, y: 0 }, 2, 2)).toBeNull()
    expect(trimSegment({ x: 0, y: 0 }, { x: 1, y: 0 }, 2, 2)).toBeNull()
  })
  it('zero-length segment returns null', () => {
    expect(trimSegment({ x: 1, y: 1 }, { x: 1, y: 1 }, 0, 0)).toBeNull()
  })
})
