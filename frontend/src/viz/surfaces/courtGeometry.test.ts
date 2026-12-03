import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  COURT, COURT_BOUNDS, COURT_LINES, COURT_ZONE_REGIONS, CORNER_JOIN_Y, PAINT_RECT, courtViewBox,
} from './courtGeometry'

const classify = (x: number, y: number): string[] => COURT_ZONE_REGIONS.filter((r) => r.contains(x, y)).map((r) => r.id)

describe('courtGeometry', () => {
  it('hoop is 5.25 ft from the baseline', () => {
    expect(COURT.hoopY).toBe(5.25)
  })
  it('three-point arc apex', () => {
    expect(COURT.hoopY + COURT.threeR).toBe(29)
  })
  it('corner join', () => {
    expect(Math.abs(CORNER_JOIN_Y - 14.2)).toBeLessThan(0.01)
  })
  it('restricted area radius 4', () => {
    expect(COURT.restrictedR).toBe(4)
  })
  it('lane is 16 ft wide', () => {
    expect(COURT.laneHalf * 2).toBe(16)
    expect(PAINT_RECT.width).toBe(16)
  })
  it('free-throw circle', () => {
    expect(COURT.freeThrowY).toBe(19)
    expect(COURT.freeThrowR).toBe(6)
  })
  it('court extent and viewBox', () => {
    expect(COURT_BOUNDS).toEqual({ xmin: -25, xmax: 25, ymin: 0, ymax: 47 })
    expect(courtViewBox()).toEqual({ width: 52, height: 49 })
  })
  it('line ids and three-point endpoints', () => {
    expect(COURT_LINES.map((l) => l.id)).toEqual(
      ['outline', 'lane', 'ft-solid', 'ft-dashed', 'restricted', 'backboard', 'rim', 'three', 'centre'])
    const three = COURT_LINES.find((l) => l.id === 'three')!
    expect(three.d.startsWith('M -22 0')).toBe(true)
    expect(three.d).toContain(' 22 14.198 V 0')
    expect(three.d.endsWith(' V 0')).toBe(true)
    expect(COURT_LINES.filter((l) => l.dashed).map((l) => l.id)).toEqual(['ft-dashed'])
  })
  it('zone region order and shape flags', () => {
    expect(COURT_ZONE_REGIONS.map((r) => r.id)).toEqual([
      'Restricted Area', 'In The Paint (Non-RA)', 'Left Corner 3', 'Right Corner 3', 'Mid-Range', 'Above the Break 3'])
    for (const r of COURT_ZONE_REGIONS) {
      expect(r.path.startsWith('M')).toBe(true)
      expect(r.evenOdd).toBe(r.id === 'In The Paint (Non-RA)')
    }
    expect((COURT_ZONE_REGIONS[1].path.match(/Z/g) ?? []).length).toBe(2)
  })
  it('classifies sample points', () => {
    expect(classify(0, 5.25)).toEqual(['Restricted Area'])
    expect(classify(0, 12)).toEqual(['In The Paint (Non-RA)'])
    expect(classify(-24, 3)).toEqual(['Left Corner 3'])
    expect(classify(24, 3)).toEqual(['Right Corner 3'])
    expect(classify(-15, 10)).toEqual(['Mid-Range'])
    expect(classify(0, 35)).toEqual(['Above the Break 3'])
    expect(classify(0, 47.5)).toEqual([])
    expect(classify(30, 10)).toEqual([])
  })
  it('zone regions partition the half court', () => {
    for (let xi = 0; xi < 500; xi++) {
      for (let yi = 0; yi < 470; yi++) {
        const x = -24.95 + xi * 0.1
        const y = 0.05 + yi * 0.1
        const hits = classify(x, y)
        if (hits.length !== 1) throw new Error(`(${x}, ${y}) in ${hits.length} zones: ${hits.join(',')}`)
      }
    }
  })
  it('defines 23.75 exactly once in the source', () => {
    const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'courtGeometry.ts'), 'utf8')
    expect(src.match(/23\.75/g)?.length).toBe(1)
  })
})
