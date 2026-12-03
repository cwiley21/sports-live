import { describe, it, expect } from 'vitest'
import { buildPassRushScene, PASS_RUSH_VIEWPORT } from './passRushTemplate'
import { validateScene } from '../core/validation'
import { fieldBounds, FIELD_WIDTH_YD } from '../surfaces/footballGeometry'
import type { MarkersLayer, VectorsLayer } from '../core/types'

const parts = (v: 'four' | 'five_plus') => {
  const s = buildPassRushScene(v)
  return {
    s,
    m: s.layers.find((l) => l.type === 'markers') as MarkersLayer,
    r: s.layers.find((l) => l.type === 'vectors') as VectorsLayer,
  }
}

describe('passRushTemplate', () => {
  it('four: 11 offense circles, 11 defense crosses, 4 rush vectors, unique ids', () => {
    const { m, r } = parts('four')
    expect(m.items.filter((i) => i.shape === 'circle' && i.group === 'offense')).toHaveLength(11)
    expect(m.items.filter((i) => i.shape === 'cross')).toHaveLength(11)
    expect(r.items).toHaveLength(4)
    expect(new Set(m.items.map((i) => i.id)).size).toBe(22)
  })

  it('five_plus: 5 vectors, D-SLOT is extra-rusher, coverage 7 vs 6', () => {
    const f = parts('five_plus')
    const four = parts('four')
    expect(f.r.items).toHaveLength(5)
    expect(f.m.items.find((i) => i.id === 'D-SLOT')!.group).toBe('extra-rusher')
    const cov = (p: typeof f) => p.m.items.filter((i) => i.shape === 'cross' && !p.r.items.some((v) => v.id === `R-${i.id}`)).length
    expect(cov(four)).toBe(7)
    expect(cov(f)).toBe(6)
  })

  it('only D-SLOT moves between variants', () => {
    const a = parts('four').m.items
    const b = parts('five_plus').m.items
    for (const item of a) {
      const other = b.find((i) => i.id === item.id)!
      if (item.id === 'D-SLOT') continue
      expect(other.at).toEqual(item.at)
    }
    expect(a.find((i) => i.id === 'D-SLOT')!.at).toEqual({ x: FIELD_WIDTH_YD / 2 - 12, y: 64.5 })
    expect(b.find((i) => i.id === 'D-SLOT')!.at).toEqual({ x: FIELD_WIDTH_YD / 2 - 6.25, y: 62.5 })
  })

  it('is illustrative, football, valid with no exclusions', () => {
    for (const v of ['four', 'five_plus'] as const) {
      const { s } = parts(v)
      expect(s.provenance).toBe('illustrative')
      expect(s.surface).toBe('football')
      const res = validateScene(s)
      expect(res.ok).toBe(true)
      expect(res.exclusions).toHaveLength(0)
    }
  })

  it('viewport is local 60/15/8 with a +/-20 yd lateral crop', () => {
    expect(PASS_RUSH_VIEWPORT).toEqual({ kind: 'local', losY: 60, aheadYd: 15, behindYd: 8, lateralYd: 20 })
    const b = fieldBounds(PASS_RUSH_VIEWPORT)
    expect(b.ymax - b.ymin).toBe(23)
    expect(b.xmax - b.xmin).toBe(40)
    expect((b.xmin + b.xmax) / 2).toBeCloseTo(FIELD_WIDTH_YD / 2, 9)
  })

  // MIN_CENTER_DISTANCE_UNITS: at 10 viewBox units per yd and marker radius 5 (diameter 10), 25 units
  // center to center leaves a 15 unit gap = 1.5x the diameter.
  const MIN_CENTER_DISTANCE_UNITS = 25
  const UNITS_PER_YD = 10

  it('every marker pair is at least 25 viewBox units apart and all sit inside the viewport', () => {
    const b = fieldBounds(PASS_RUSH_VIEWPORT)
    for (const v of ['four', 'five_plus'] as const) {
      const items = parts(v).m.items
      for (const it of items) {
        expect(it.at.x).toBeGreaterThanOrEqual(b.xmin)
        expect(it.at.x).toBeLessThanOrEqual(b.xmax)
        expect(it.at.y).toBeGreaterThanOrEqual(b.ymin)
        expect(it.at.y).toBeLessThanOrEqual(b.ymax)
      }
      for (let i = 0; i < items.length; i++) {
        for (let j = i + 1; j < items.length; j++) {
          const d = Math.hypot(items[i].at.x - items[j].at.x, items[i].at.y - items[j].at.y) * UNITS_PER_YD
          expect(d, `${items[i].id} vs ${items[j].id} (${v})`).toBeGreaterThanOrEqual(MIN_CENTER_DISTANCE_UNITS - 1e-9)
        }
      }
    }
  })

  it('OL are spaced 2.5 yd and DL line up over the gaps', () => {
    const items = parts('four').m.items
    const xs = (p: string) => items.filter((i) => i.id.startsWith(p)).map((i) => i.at.x - FIELD_WIDTH_YD / 2)
    expect(xs('O-OL')).toEqual([-5, -2.5, 0, 2.5, 5])
    expect(xs('D-DL')).toEqual([-3.75, -1.25, 1.25, 3.75])
  })

  it('arrows point toward the QB (down the field toward the backfield)', () => {
    for (const v of ['four', 'five_plus'] as const) {
      for (const a of parts(v).r.items) expect(a.to.y).toBeLessThan(a.from.y)
    }
  })

  describe('ballLateral option', () => {
    const OFF = 3.083
    const playersOf = (v: 'four' | 'five_plus', o?: { ballLateral?: number | null }) =>
      (buildPassRushScene(v, o).layers.find((l) => l.id === 'markers') as MarkersLayer).items

    it('shifts the formation and adds one Ball spot marker', () => {
      const base = playersOf('four')
      const moved = playersOf('four', { ballLateral: OFF })
      for (const b of base) {
        const m = moved.find((i) => i.id === b.id)!
        if (b.at.x - FIELD_WIDTH_YD / 2 + OFF <= 19.5) expect(m.at.x).toBeCloseTo(b.at.x + OFF, 9)
        else expect(m.at.x).toBeCloseTo(FIELD_WIDTH_YD / 2 + 19.5, 9)
        expect(m.at.y).toBe(b.at.y)
      }
      const ball = buildPassRushScene('four', { ballLateral: OFF }).layers.find((l) => l.id === 'ball') as MarkersLayer
      expect(ball.items).toHaveLength(1)
      expect(ball.items[0].label).toBe('Ball spot')
      expect(ball.items[0].at.x).toBeCloseTo(FIELD_WIDTH_YD / 2 + OFF, 9)
    })

    it('keeps 4v7 and 5v6 counts, validity and spacing', () => {
      for (const v of ['four', 'five_plus'] as const) {
        for (const lat of [-OFF, 0, OFF]) {
          const s = buildPassRushScene(v, { ballLateral: lat })
          const res = validateScene(s)
          expect(res.ok).toBe(true)
          expect(res.exclusions).toHaveLength(0)
          const items = playersOf(v, { ballLateral: lat })
          expect(items.filter((i) => i.group === 'offense')).toHaveLength(11)
          expect(items.filter((i) => i.shape === 'cross')).toHaveLength(11)
          for (let i = 0; i < items.length; i++)
            for (let j = i + 1; j < items.length; j++)
              expect(Math.hypot(items[i].at.x - items[j].at.x, items[i].at.y - items[j].at.y) * 10).toBeGreaterThanOrEqual(25 - 1e-9)
        }
      }
    })

    it('ignores absent and non-finite offsets (no ball marker, center geometry)', () => {
      const base = JSON.stringify(buildPassRushScene('four'))
      for (const o of [undefined, {}, { ballLateral: null }, { ballLateral: NaN }, { ballLateral: Infinity }]) {
        expect(JSON.stringify(buildPassRushScene('four', o))).toBe(base)
      }
      expect(buildPassRushScene('four').layers.some((l) => l.id === 'ball')).toBe(false)
    })
  })
})
