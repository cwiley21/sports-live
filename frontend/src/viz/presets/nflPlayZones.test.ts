import { describe, it, expect } from 'vitest'
import { NFL_DEPTH_BANDS, NFL_DEPTH_FIXTURE, nflDepthBandStats } from './nflPlayZones'

describe('nflPlayZones', () => {
  it('bands are ordered', () => {
    expect(NFL_DEPTH_BANDS.map((b) => b.id)).toEqual(['Behind line', '0-5', '5-10', '10-15', '15-20', '20+'])
  })

  it('bands are half-open and ignore x', () => {
    const id = (y: number, x = 0) => NFL_DEPTH_BANDS.find((b) => b.contains(x, y))?.id ?? null
    expect(id(0)).toBe('0-5')
    expect(id(4.99)).toBe('0-5')
    expect(id(5)).toBe('5-10')
    expect(id(20)).toBe('20+')
    expect(id(80, 20)).toBe('20+')
    expect(id(7, -20)).toBe('5-10')
    expect(id(-0.1)).toBe('Behind line')
    expect(id(-30)).toBe('Behind line')
    expect(id(0)).toBe('0-5')
  })

  it('fixture totals per band', () => {
    expect(NFL_DEPTH_FIXTURE).toHaveLength(24)
    const stats = nflDepthBandStats(NFL_DEPTH_FIXTURE)
    expect(stats.map((s) => [s.id, s.numerator, s.denominator])).toEqual([
      ['Behind line', 0, 0],
      ['0-5', 4, 6],
      ['5-10', 3, 6],
      ['10-15', 2, 5],
      ['15-20', 1, 4],
      ['20+', 1, 3],
    ])
    expect(stats[1].rate).toBeCloseTo(4 / 6)
  })

  it('an empty band has a null rate', () => {
    const stats = nflDepthBandStats([{ airYards: 2, completed: true }])
    expect(stats[1]).toMatchObject({ numerator: 1, denominator: 1, rate: 1 })
    expect(stats[4]).toMatchObject({ id: '15-20', rate: null, sampleSize: 0 })
  })

  it('negative air yards are counted, not dropped (assigned counts sum to the input)', () => {
    const throws = [
      { airYards: -4, completed: true },
      { airYards: -0.5, completed: false },
      { airYards: 3, completed: true },
      { airYards: 22, completed: false },
    ]
    const stats = nflDepthBandStats(throws)
    expect(stats.reduce((n, s) => n + s.denominator, 0)).toBe(throws.length)
    expect(stats[0]).toMatchObject({ id: 'Behind line', numerator: 1, denominator: 2, rate: 0.5 })
  })
})
