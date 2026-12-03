import { describe, it, expect } from 'vitest'
import {
  PLATE_WIDTH_FT, ZONE_BOX, STRIKEZONE_BOUNDS, STRIKEZONE_VIEWBOX, STRIKEZONE_PROVENANCE,
  platePolygon, zoneGridLines,
} from './strikeZoneGeometry'

describe('strikeZoneGeometry', () => {
  it('plate is 17 inches wide', () => {
    expect(PLATE_WIDTH_FT).toBeCloseTo(17 / 12, 9)
    const p = platePolygon()
    expect(p).toHaveLength(5)
    expect(p[0][0]).toBeCloseTo(-17 / 24, 9)
    expect(p[1][0] - p[0][0]).toBeCloseTo(PLATE_WIDTH_FT, 9)
    expect(p[0][1]).toBe(0)
    expect(p[1][1]).toBe(0)
    expect(p[3]).toEqual([0, -0.5])
  })
  it('zone box 1.5 to 3.5 ft', () => {
    expect(ZONE_BOX.xmin).toBeCloseTo(-17 / 24, 9)
    expect(ZONE_BOX.xmax).toBeCloseTo(17 / 24, 9)
    expect(ZONE_BOX.zmin).toBe(1.5)
    expect(ZONE_BOX.zmax).toBe(3.5)
  })
  it('inner grid has 2 vertical and 2 horizontal lines at thirds', () => {
    const g = zoneGridLines()
    const v = g.filter((l) => l.x1 === l.x2)
    const h = g.filter((l) => l.y1 === l.y2)
    expect(v).toHaveLength(2)
    expect(h).toHaveLength(2)
    expect(v[0].x1).toBeCloseTo(ZONE_BOX.xmin + PLATE_WIDTH_FT / 3, 9)
    expect(h[1].y1).toBeCloseTo(1.5 + (2 * 2) / 3, 9)
  })
  it('viewBox sizes', () => {
    expect(STRIKEZONE_BOUNDS).toEqual({ xmin: -1.75, xmax: 1.75, ymin: -0.5, ymax: 4.75 })
    expect(STRIKEZONE_VIEWBOX).toEqual({ width: 350, height: 525 })
    expect(STRIKEZONE_PROVENANCE).toBe('illustrative')
  })
})
