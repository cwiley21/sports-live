import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { ShotZone } from '../../api/nbaAnalytics'
import { COURT_ZONE_REGIONS } from '../surfaces/courtGeometry'
import { estimateTextWidthUnits } from '../core/text'
import {
  BEST_ZONE_MIN_ATTEMPTS,
  MAX_DRAWN_POINTS,
  NBA_ZONE_SHAPES,
  bestShotZone,
  nbaShotsToZoneStats,
  nbaZoneShape,
  nbaZoneStats,
  prepareNbaShots,
  sourceToCourt,
  totalAttempts,
  zoneOpacity,
  zoneTone,
} from './nbaShotChart'

const zone = (z: string, fga: number, delta: number | null, fgm = 0): ShotZone => ({
  zone: z,
  fgm,
  fga,
  pct: fga ? fgm / fga : 0,
  league_pct: delta === null ? null : 0.4,
  delta,
})

describe('nbaShotChart adapter', () => {
  it('source frame conversion', () => {
    expect(sourceToCourt(0, 0)).toEqual({ x: 0, y: 5.25 })
    expect(sourceToCourt(250, 0)).toEqual({ x: 25, y: 5.25 })
    expect(sourceToCourt(-220, -52.5)).toEqual({ x: -22, y: 0 })
  })

  it('caps at 2500 before filtering', () => {
    const pts = Array.from({ length: 3000 }, (_, i) => ({ x: 0, y: 0, made: i % 2 === 0 }))
    const r = prepareNbaShots(pts)
    expect(MAX_DRAWN_POINTS).toBe(2500)
    expect(r.drawn.length).toBe(2500)
    expect(r.makes.length + r.misses.length).toBe(2500)
    // Points beyond the cap are never drawn even when valid; invalid ones inside it are dropped.
    const mixed = [...Array.from({ length: 2500 }, () => ({ x: 9999, y: 0, made: true })), { x: 0, y: 0, made: true }]
    expect(prepareNbaShots(mixed).drawn.length).toBe(0)
  })

  it('drops non-finite and out-of-court points and keeps the edge', () => {
    const r = prepareNbaShots([
      { x: Number.NaN, y: 0, made: true },
      { x: 251, y: 0, made: true },
      { x: 0, y: -53, made: true },
      { x: 0, y: 418, made: false },
      { x: 250, y: -52.5, made: true },
      { x: 0, y: 417.5, made: false },
    ])
    expect(r.dropped).toBe(4)
    expect(r.makes).toHaveLength(1)
    expect(r.misses).toHaveLength(1)
    expect(prepareNbaShots(null).drawn).toEqual([])
  })

  it('zone opacity', () => {
    expect(zoneOpacity(0)).toBeCloseTo(0.12)
    expect(zoneOpacity(null)).toBeCloseTo(0.12)
    expect(zoneOpacity(0.05)).toBeCloseTo(0.395)
    expect(zoneOpacity(0.1)).toBeCloseTo(0.67)
    expect(zoneOpacity(0.3)).toBeCloseTo(0.67)
    expect(zoneOpacity(-0.3)).toBeCloseTo(0.67)
  })

  it('zone tone', () => {
    expect(zoneTone(0.001)).toBe('above')
    for (const d of [0, -0.02, null, Number.NaN]) expect(zoneTone(d)).toBe('below')
  })

  it('best shot zone', () => {
    expect(BEST_ZONE_MIN_ATTEMPTS).toBe(20)
    expect(bestShotZone([zone('Mid-Range', 0, 0.1)])).toBeNull()
    const sampled = zone('Mid-Range', 20, 0.02)
    expect(bestShotZone([zone('Above the Break 3', 19, 0.2), sampled])).toBe(sampled)
    const noLeague = zone('Left Corner 3', 50, null)
    const small = zone('Right Corner 3', 25, 0.01)
    expect(bestShotZone([noLeague, small])).toBe(small)
    const most = zone('Restricted Area', 40, null)
    expect(bestShotZone([zone('Mid-Range', 10, 0.3), most])).toBe(most)
    expect(totalAttempts([zone('a', 10, null), { ...zone('b', 5, null), fga: Number.NaN }])).toBe(10)
  })

  it('zone shapes use court geometry', () => {
    expect(NBA_ZONE_SHAPES.map((s) => s.zone)).toEqual([
      'Restricted Area',
      'In The Paint (Non-RA)',
      'Mid-Range',
      'Left Corner 3',
      'Right Corner 3',
      'Above the Break 3',
    ])
    for (const s of NBA_ZONE_SHAPES) {
      const r = COURT_ZONE_REGIONS.find((c) => c.id === s.zone)!
      expect(s.d).toBe(r.path)
      expect(s.evenOdd).toBe(r.evenOdd)
    }
    expect(nbaZoneShape('In The Paint (Non-RA)')!.evenOdd).toBe(true)
    expect(nbaZoneShape('Restricted Area')!.label.nameLines).toEqual(['Restricted', 'area'])
    expect(nbaZoneShape('Right Corner 3')!.label.leader).toEqual({ x1: 9.8, y1: 2.45, x2: 23.5, y2: 2.45 })
    expect(nbaZoneShape('Backcourt')).toBeUndefined()
  })

  it('labels fit at 312px', () => {
    for (const pxPerFt of [312 / 52, 480 / 52]) {
      const showDelta = pxPerFt >= 8
      for (const s of NBA_ZONE_SHAPES) {
        const strings: { t: string; px: number }[] = s.label.nameLines.map((t) => ({ t, px: 11 }))
        if (s.minDimFt * pxPerFt >= 40) {
          strings.push({ t: '100.0%', px: 13 })
          if (showDelta) {
            strings.push({ t: '+10.0 pts vs lg', px: 11 })
            strings.push({ t: 'n=2,500 shots', px: 11 })
          }
        }
        const heights = strings.map((l) => (l.px / pxPerFt) * 1.25)
        const total = heights.reduce((a, b) => a + b, 0)
        expect(s.label.y - total / 2).toBeGreaterThanOrEqual(-1)
        expect(s.label.y + total / 2).toBeLessThanOrEqual(48)
        for (const l of strings) {
          const w = estimateTextWidthUnits(l.t, l.px, pxPerFt)
          const [lo, hi] =
            s.label.anchor === 'start'
              ? [s.label.x, s.label.x + w]
              : s.label.anchor === 'end'
                ? [s.label.x - w, s.label.x]
                : [s.label.x - w / 2, s.label.x + w / 2]
          expect(lo).toBeGreaterThanOrEqual(-26)
          expect(hi).toBeLessThanOrEqual(26)
        }
      }
    }
  })

  it('zone stats via the shared module', () => {
    const stats = nbaZoneStats([zone('Mid-Range', 10, 0.1, 4), zone('Backcourt', 0, null)])
    expect(stats[0]).toMatchObject({ id: 'Mid-Range', numerator: 4, denominator: 10, rate: 0.4, sampleSize: 10 })
    expect(stats[1]).toMatchObject({ rate: null, sampleSize: 0 })
  })

  it('shots aggregate into court regions', () => {
    const pts = [
      { x: 0, y: 0, made: true },
      { x: 0, y: 0, made: false },
      { x: 235, y: 0, made: true },
      { x: 0, y: 300, made: false },
    ]
    const stats = nbaShotsToZoneStats(pts)
    const by = Object.fromEntries(stats.map((s) => [s.id, s]))
    expect(by['Restricted Area']).toMatchObject({ numerator: 1, denominator: 2, rate: 0.5 })
    expect(by['Right Corner 3']).toMatchObject({ numerator: 1, denominator: 1 })
    expect(by['Above the Break 3']).toMatchObject({ numerator: 0, denominator: 1 })
    expect(stats.reduce((a, s) => a + s.denominator, 0)).toBe(4)
  })

  it('has one conversion and no hard-coded court constants', () => {
    const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'nbaShotChart.ts'), 'utf8')
    expect(src).not.toContain('23.75')
    expect(src).not.toContain('5.25')
    expect(src.split('/ 10').length - 1).toBe(2)
  })

  it('drops null or non-finite coordinates and a null made flag instead of coercing them', () => {
    const bad = [
      { x: null, y: 0, made: true },
      { x: 0, y: null, made: true },
      { x: Number.POSITIVE_INFINITY, y: 0, made: true },
      { x: 0, y: 0, made: null },
      { x: undefined, y: 0, made: false },
    ] as unknown as Parameters<typeof prepareNbaShots>[0]
    const r = prepareNbaShots([...(bad ?? []), { x: 0, y: 0, made: false }])
    expect(r.drawn).toHaveLength(1)
    expect(r.misses).toHaveLength(1)
    expect(r.makes).toHaveLength(0)
    expect(r.dropped).toBe(5)
  })

  it('bestShotZone ignores a NaN delta', () => {
    const z = (zone: string, delta: number | null): ShotZone =>
      ({ zone, fga: 30, fgm: 15, pct: 0.5, delta }) as unknown as ShotZone
    const best = bestShotZone([z('a', Number.NaN), z('b', 0.04), z('c', 0.02)])
    expect(best?.zone).toBe('b')
    expect(bestShotZone([z('a', Number.NaN), z('b', 0.04)])?.zone).toBe('b')
  })
})
