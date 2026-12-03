import { describe, it, expect } from 'vitest'
import {
  BASE_DISTANCE_FT, BASES, HOME, MOUND, DIAMOND_BOUNDS, DIAMOND_VIEWBOX, DIAMOND_PROVENANCE,
  FOUL_LINE_FT, foulLines, basePolygon, grassInfieldPolygon, baseSquareCorners,
} from './diamondGeometry'

const dist = (a: { x: number; y: number }, b: { x: number; y: number }) => Math.hypot(a.x - b.x, a.y - b.y)

describe('diamondGeometry', () => {
  it('bases are 90 ft apart', () => {
    expect(BASE_DISTANCE_FT).toBe(90)
    expect(dist(HOME, BASES.first)).toBeCloseTo(90, 2)
    expect(dist(BASES.first, BASES.second)).toBeCloseTo(90, 2)
    expect(dist(BASES.second, BASES.third)).toBeCloseTo(90, 2)
    expect(dist(BASES.third, HOME)).toBeCloseTo(90, 2)
    expect(BASES.second.x).toBe(0)
    expect(BASES.second.y).toBeCloseTo(127.28, 2)
    expect(BASES.first.x).toBeCloseTo(63.64, 2)
    expect(BASES.third.x).toBeCloseTo(-BASES.first.x, 9)
    expect(BASES.third.y).toBeCloseTo(BASES.first.y, 9)
  })
  it('mound', () => {
    expect(MOUND).toEqual({ x: 0, y: 60.5, dirtRadius: 9 })
  })
  it('foul lines at 45 degrees', () => {
    const [r, l] = foulLines()
    expect((r.y2 - r.y1) / (r.x2 - r.x1)).toBeCloseTo(1, 9)
    expect((l.y2 - l.y1) / (l.x2 - l.x1)).toBeCloseTo(-1, 9)
    expect(Math.hypot(r.x2, r.y2)).toBeCloseTo(FOUL_LINE_FT, 9)
    expect(Math.hypot(l.x2, l.y2)).toBeCloseTo(FOUL_LINE_FT, 9)
  })
  it('grass infield is inset strictly inside the base diamond', () => {
    const outer = basePolygon()
    const inner = grassInfieldPolygon()
    const c = { x: 0, y: BASES.first.y }
    outer.forEach((o, i) => expect(dist(inner[i], c)).toBeLessThan(dist(o, c)))
    expect(dist(outer[0], c) - dist(inner[0], c)).toBeCloseTo(3 * Math.SQRT2, 9)
  })
  it('base squares are 1.25 ft', () => {
    const [a, b] = baseSquareCorners(BASES.first)
    expect(dist(a, b)).toBeCloseTo(1.25, 9)
  })
  it('viewBox sizes', () => {
    expect(DIAMOND_BOUNDS).toEqual({ xmin: -110, xmax: 110, ymin: -15, ymax: 165 })
    expect(DIAMOND_VIEWBOX).toEqual({ width: 440, height: 360 })
    expect(DIAMOND_PROVENANCE).toBe('illustrative')
  })
})
