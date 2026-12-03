import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { assignZone, assignZones, aggregateZones, fromGroupedZones, isSmallSample, type ZoneRegion } from './zones'

const regions: ZoneRegion[] = [
  { id: 'a', contains: (x) => x >= 0 && x <= 5 },
  { id: 'b', contains: (x) => x >= 5 && x <= 10 },
]

describe('zones', () => {
  it('first match wins on a shared boundary', () => {
    expect(assignZone({ x: 5, y: 0 }, regions)).toBe('a')
    expect(assignZone({ x: 7, y: 0 }, regions)).toBe('b')
    expect(assignZone({ x: 11, y: 0 }, regions)).toBeNull()
  })

  it('assignZones puts every event in exactly one list', () => {
    const ev = [{ x: 1 }, { x: 5 }, { x: 8 }, { x: 99 }, { x: NaN }]
    const { byZone, unassigned } = assignZones(ev, regions, (e) => ({ x: e.x, y: 0 }))
    const total = Array.from(byZone.values()).reduce((s, l) => s + l.length, 0) + unassigned.length
    expect(total).toBe(ev.length)
    expect(byZone.get('a')).toHaveLength(2)
    expect(unassigned).toHaveLength(2)
  })

  it('rate is computed after aggregation, not averaged', () => {
    const byZone = new Map([['a', [{ s: 1 }, { s: 0 }, { s: 0 }]], ['b', [{ s: 1 }, { s: 1 }, { s: 0 }]]])
    const [a, b] = aggregateZones(['a', 'b'], byZone, (e) => e.s === 1)
    expect(a.rate).toBeCloseTo(1 / 3)
    expect(b.rate).toBeCloseTo(2 / 3)
    const merged = fromGroupedZones([{ id: 'z', numerator: 1, denominator: 3 }, { id: 'z', numerator: 2, denominator: 3 }])
    expect(merged[0].rate).toBe(0.5)
    expect(merged[0].numerator).toBe(3)
    expect(merged[0].denominator).toBe(6)
  })

  it('empty zone has null rate and zero sample', () => {
    const [a] = aggregateZones(['a'], new Map(), () => true)
    expect(a.rate).toBeNull()
    expect(a.sampleSize).toBe(0)
    expect(fromGroupedZones([{ id: 'q', numerator: 0, denominator: 0 }])[0].rate).toBeNull()
  })

  it('sampleSize equals denominator and order follows region ids', () => {
    const byZone = new Map([['b', [1, 2]], ['a', [3]]])
    const out = aggregateZones(['a', 'b'], byZone, () => true)
    expect(out.map((s) => s.id)).toEqual(['a', 'b'])
    expect(out.map((s) => s.sampleSize)).toEqual([1, 2])
  })

  it('fromGroupedZones treats negative or non-finite counts as zero', () => {
    const [s] = fromGroupedZones([{ id: 'x', numerator: -2, denominator: NaN }])
    expect(s).toEqual({ id: 'x', numerator: 0, denominator: 0, rate: null, sampleSize: 0 })
  })

  it('isSmallSample is false for empty and large zones', () => {
    expect(isSmallSample({ sampleSize: 0 }, 5)).toBe(false)
    expect(isSmallSample({ sampleSize: 3 }, 5)).toBe(true)
    expect(isSmallSample({ sampleSize: 5 }, 5)).toBe(false)
  })

  it('logic files stay sport-neutral', () => {
    const dir = dirname(fileURLToPath(import.meta.url))
    for (const f of ['zones.ts', 'scatter.ts']) {
      const src = readFileSync(resolve(dir, f), 'utf8')
      expect(src).not.toMatch(/nba|nfl|court|field goal|yard/i)
    }
  })

  it('clamps a numerator above its denominator so the rate never exceeds 1', () => {
    const [z] = fromGroupedZones([{ id: 'a', numerator: 9, denominator: 4 }])
    expect(z).toMatchObject({ numerator: 4, denominator: 4, rate: 1 })
  })
})
