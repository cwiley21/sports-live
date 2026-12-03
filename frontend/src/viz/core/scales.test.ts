import { describe, it, expect } from 'vitest'
import {
  createSequentialScale,
  createDivergingScale,
  createCategoricalScale,
  MISSING,
  isUnstableRate,
} from './scales'

describe('sequential scale', () => {
  const s = createSequentialScale({ max: 100 })

  it('has a fixed domain [0, max] and 5 monotone steps', () => {
    expect(s.domain).toEqual([0, 100])
    const steps = [0, 10, 25, 40, 60, 80, 100].map((v) => s.style(v).step)
    expect(steps).toEqual([0, 1, 2, 3, 4, 5, 5])
    for (let i = 1; i < steps.length; i += 1) expect(steps[i]).toBeGreaterThanOrEqual(steps[i - 1])
  })

  it('values below the first threshold are unshaded, not missing', () => {
    const low = s.style(3)
    expect(low.step).toBe(0)
    expect(low.cssVar).toBeNull()
    expect(low.kind).toBe('unshaded')
  })

  it('MISSING differs from the lowest sequential step', () => {
    const low = s.style(0)
    expect(MISSING).not.toEqual(low)
    expect(MISSING.kind).toBe('missing')
    expect(MISSING.glyph).toBe('—')
    expect(MISSING.cssVar).toBeNull()
    for (const v of [null, undefined, NaN]) expect(s.style(v)).toBe(MISSING)
  })

  it('rejects non-increasing thresholds', () => {
    expect(() => createSequentialScale({ max: 1, thresholds: [1, 1, 2, 3, 4] })).toThrow()
  })
})

describe('diverging scale', () => {
  const d = createDivergingScale()

  it('has baseline 0 and domain +-10', () => {
    expect(d.baseline).toBe(0)
    expect(d.domain).toEqual([-10, 10])
  })

  it('positive gets up glyph and above token, negative down glyph and below token', () => {
    expect(d.style(4)).toMatchObject({ glyph: '▲', cssVar: 'zone-above' })
    expect(d.style(-4)).toMatchObject({ glyph: '▼', cssVar: 'zone-below' })
  })

  it('a value that rounds to 0.0 carries no glyph', () => {
    for (const v of [0, 0.04, -0.04]) {
      const st = d.style(v)
      expect(st.glyph).toBeNull()
      expect(st.kind).toBe('level')
      expect(st).not.toEqual(MISSING)
    }
  })

  it('a value of 15 resolves to the end step while its carried value is 15', () => {
    const end = d.style(10)
    const over = d.style(15)
    expect(over.step).toBe(end.step)
    expect(over.value).toBe(15)
    expect(d.style(-15).value).toBe(-15)
  })

  it('steps grow with magnitude', () => {
    expect(d.style(1).step).toBeLessThanOrEqual(d.style(5).step)
    expect(d.style(5).step).toBeLessThanOrEqual(d.style(9).step)
  })

  it('null, undefined and NaN map to MISSING', () => {
    for (const v of [null, undefined, NaN]) expect(d.style(v)).toBe(MISSING)
  })

  it('legend carries visible text', () => {
    const texts = d.legend().map((e) => e.text)
    expect(texts).toEqual([
      '10 pts or more below',
      'Level with league',
      '10 pts or more above',
      'Missing (—): no value',
    ])
  })
})

describe('categorical scale', () => {
  const c = createCategoricalScale()

  it('has three entries, each with a text label', () => {
    expect(c.entries).toHaveLength(3)
    expect(c.entries.map((e) => e.cssVar)).toEqual(['hex', 'zone-above-edge', 'zone-below-edge'])
    for (const e of c.entries) expect(e.label.length).toBeGreaterThan(0)
  })

  it('unknown or null ids map to MISSING', () => {
    expect(c.style('nope')).toBe(MISSING)
    expect(c.style(null)).toBe(MISSING)
    expect(c.style('hex').cssVar).toBe('hex')
  })

  it('legend ends with the missing entry', () => {
    const l = c.legend()
    expect(l[l.length - 1].text).toBe('Missing (—): no value')
  })
})

describe('sequential scale guards (WR-05)', () => {
  it.each([0, -5, NaN, Infinity])('does not throw for max %s and shades nothing', (max) => {
    const scale = createSequentialScale({ max })
    expect(scale.style(0).step).toBe(0)
    expect(scale.style(null)).toBe(MISSING)
    expect(scale.legend().length).toBe(7)
  })

  it('formats thresholds without float noise', () => {
    const texts = createSequentialScale({ max: 3 }).legend().map((e) => e.text)
    expect(texts.some((t) => /\d\.\d{6,}/.test(t))).toBe(false)
    expect(texts[0]).toBe('Below 0.3: not shaded')
    expect(texts[1]).toBe('0.3 or more')
  })
})

describe('isUnstableRate', () => {
  it('is true only below minSample', () => {
    expect(isUnstableRate(19, 20)).toBe(true)
    expect(isUnstableRate(20, 20)).toBe(false)
    expect(isUnstableRate(0, 20)).toBe(true)
  })
})
