import { describe, it, expect } from 'vitest'
import {
  FIELD_VIEW_DEPTH_BANDS, FIELD_VIEW_LANES, ZONE_RECTS, GAP_POINTS, RUN_GAP_ORIGIN, ROUTE_TEMPLATES, ROUTE_STEM,
  GENERIC_ROUTE, routeTemplateFor, ballSpotX, localLateral, THROW_ZONE_VIEWPORT, RUN_GAP_VIEWPORT, ROUTE_TREE_VIEWPORT,
} from './fieldViewTemplates'
import { FIELD_WIDTH_YD, HASH_LEFT_X, HASH_RIGHT_X } from '../surfaces/footballGeometry'

const C = FIELD_WIDTH_YD / 2

describe('depth bands and zone rects', () => {
  it('lanes are 13.33 yd wide and cover -20..20', () => {
    expect(FIELD_VIEW_LANES).toHaveLength(3)
    for (const l of FIELD_VIEW_LANES) expect(l.toX - l.fromX).toBeCloseTo(13.333, 2)
    expect(FIELD_VIEW_LANES[0].fromX).toBe(-20)
    expect(FIELD_VIEW_LANES[2].toX).toBeCloseTo(20, 9)
    expect(FIELD_VIEW_LANES[0].toX).toBeCloseTo(FIELD_VIEW_LANES[1].fromX, 9)
  })
  it('has exactly four bands with backend keys and ranges', () => {
    expect(FIELD_VIEW_DEPTH_BANDS.map((b) => [b.key, b.fromYd, b.toYd])).toEqual([
      ['behind_los', -6, 0], ['short', 0, 10], ['intermediate', 10, 20], ['deep', 20, 40],
    ])
    expect(FIELD_VIEW_DEPTH_BANDS.map((b) => b.label)).toEqual(['Behind LOS', 'Short', 'Intermediate', 'Deep'])
  })
  it('builds 12 non-overlapping rects on band edges', () => {
    expect(ZONE_RECTS).toHaveLength(12)
    const boxes = ZONE_RECTS.map((r) => {
      const xs = r.corners.map((p) => p.x)
      const ys = r.corners.map((p) => p.y)
      return { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) }
    })
    boxes.forEach((a, i) => boxes.forEach((b, j) => {
      if (i >= j) return
      const ox = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0)
      const oy = Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0)
      expect(ox > 1e-9 && oy > 1e-9).toBe(false)
    }))
    const ys = new Set(boxes.flatMap((b) => [b.y0 - 60, b.y1 - 60]))
    expect([...ys].sort((a, b) => a - b)).toEqual([-6, 0, 10, 20, 40])
  })
  it('viewports match the UI-SPEC', () => {
    expect(THROW_ZONE_VIEWPORT).toMatchObject({ aheadYd: 40, behindYd: 6, lateralYd: 20 })
    expect(RUN_GAP_VIEWPORT).toMatchObject({ aheadYd: 6, behindYd: 8 })
    expect(ROUTE_TREE_VIEWPORT).toMatchObject({ aheadYd: 25, behindYd: 2 })
  })
})

describe('gap points', () => {
  it('has the seven drawable gaps at the spec lateral values and y +1.5', () => {
    const lat = Object.fromEntries(Object.entries(GAP_POINTS).map(([k, p]) => [k, Math.round((p.x - C) * 1e6) / 1e6]))
    expect(lat).toEqual({ left_end: -16, left_tackle: -9, left_guard: -4.5, middle: 0, right_guard: 4.5, right_tackle: 9, right_end: 16 })
    for (const p of Object.values(GAP_POINTS)) expect(p.y).toBe(61.5)
    for (const k of ['left_unknown_gap', 'right_unknown_gap', 'not_recorded']) expect(k in GAP_POINTS).toBe(false)
    expect(RUN_GAP_ORIGIN).toEqual({ x: C, y: 55 })
  })
})

describe('route templates', () => {
  const LABELS = ['ANGLE', 'CORNER', 'CROSS', 'DEEP OUT', 'FLAT', 'GO', 'HITCH', 'HITCH/CURL', 'IN', 'IN/DIG', 'OUT', 'POST',
    'QUICK OUT', 'SCREEN', 'SHALLOW CROSS/DRAG', 'SLANT', 'SWING', 'TEXAS/ANGLE', 'WHEEL']
  it('covers every research label with fixed 2+ point polylines', () => {
    for (const l of LABELS) {
      const t = routeTemplateFor(l)
      expect(t).toBe(ROUTE_TEMPLATES[l])
      expect(t.length).toBeGreaterThanOrEqual(2)
      for (const p of t) {
        expect(Number.isFinite(p.x)).toBe(true)
        expect(Number.isFinite(p.y)).toBe(true)
      }
    }
    expect(Object.keys(ROUTE_TEMPLATES).sort()).toEqual([...LABELS].sort())
  })
  it('falls back to the generic branch', () => {
    expect(routeTemplateFor('unknown')).toBe(GENERIC_ROUTE)
    expect(routeTemplateFor('SOMETHING NEW')).toBe(GENERIC_ROUTE)
    expect(routeTemplateFor('constructor')).toBe(GENERIC_ROUTE)
    expect(routeTemplateFor(null)).toBe(GENERIC_ROUTE)
  })
  it('stem runs (0,0) to (0,6)', () => {
    expect(ROUTE_STEM.map((p) => [p.x - C, p.y - 60])).toEqual([[0, 0], [0, 6]])
  })
})

describe('hash mapping', () => {
  it('maps hash to ball spot x', () => {
    expect(ballSpotX('L')).toBe(HASH_LEFT_X)
    expect(ballSpotX('L')).toBeCloseTo(23.583, 3)
    expect(ballSpotX('R')).toBe(HASH_RIGHT_X)
    expect(ballSpotX('R')).toBeCloseTo(29.75, 2)
    expect(ballSpotX('M')).toBe(C)
    expect(ballSpotX(null)).toBe(C)
    expect(localLateral(C + 3)).toBeCloseTo(3, 9)
  })
})
