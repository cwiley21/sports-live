import { describe, it, expect } from 'vitest'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { contrastRatio } from '../viz/core/contrast'
import { DIAMOND_BOUNDS, nbaShotsToZoneStats } from '../viz'
import {
  CONTRAST_BOARD, makeCourtZonesFixture, makeDiamondMarkers, makePitches, makeShotPoints,
} from './crossSportFixtures'

const SRC = resolve(__dirname, '..')

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) walk(p, out)
    else if (/\.(ts|tsx)$/.test(name)) out.push(p)
  }
  return out
}

describe('cross-sport fixtures', () => {
  it('court zones fixture covers every state', () => {
    const z = makeCourtZonesFixture()
    const by = (n: string) => z.find((x) => x.zone === n)!
    expect(z).toHaveLength(7)
    expect(by('Restricted Area').delta).toBeCloseTo(0.08)
    expect(by('Mid-Range').delta).toBeCloseTo(-0.04)
    expect(by('Left Corner 3').fga).toBe(12)
    expect(by('Right Corner 3').league_pct).toBeNull()
    expect(by('Right Corner 3').delta).toBeNull()
    expect(by('In The Paint (Non-RA)').fga).toBe(0)
    expect(by('Above the Break 3').delta).toBeCloseTo(0.02)
    for (const x of z) expect(Number.isFinite(x.pct) && Number.isFinite(x.fga)).toBe(true)
  })

  it('dense shots land in at least 5 zones', () => {
    expect(makeShotPoints('sparse')).toHaveLength(12)
    expect(makeShotPoints('dense')).toHaveLength(2500)
    for (const p of makeShotPoints('dense')) {
      expect(Number.isFinite(p.x) && Number.isFinite(p.y) && typeof p.made === 'boolean').toBe(true)
    }
    const stats = nbaShotsToZoneStats(makeShotPoints('dense'))
    expect(stats.filter((s) => s.denominator > 0).length).toBeGreaterThanOrEqual(5)
    const sparse = nbaShotsToZoneStats(makeShotPoints('sparse'))
    expect(sparse.filter((s) => s.denominator > 0).length).toBeGreaterThanOrEqual(3)
  })

  it('fixtures are deterministic', () => {
    expect(makeShotPoints('dense')).toEqual(makeShotPoints('dense'))
    expect(makePitches('dense')).toEqual(makePitches('dense'))
    expect(makeCourtZonesFixture()).toEqual(makeCourtZonesFixture())
    expect(makeDiamondMarkers()).toEqual(makeDiamondMarkers())
    expect([0, 12, 60]).toEqual((['empty', 'sparse', 'dense'] as const).map((k) => makePitches(k).length))
    const p = makePitches('dense')
    expect(p.some((x) => x.inZone) && p.some((x) => !x.inZone)).toBe(true)
    const m = makeDiamondMarkers()
    expect(m).toHaveLength(6)
    for (const pt of m) {
      expect(pt.x >= DIAMOND_BOUNDS.xmin && pt.x <= DIAMOND_BOUNDS.xmax).toBe(true)
      expect(pt.y >= DIAMOND_BOUNDS.ymin && pt.y <= DIAMOND_BOUNDS.ymax).toBe(true)
    }
  })

  it('contrast board hex values match viz.css', () => {
    const css = readFileSync(join(SRC, 'viz', 'viz.css'), 'utf8')
    for (const row of CONTRAST_BOARD) {
      for (const side of [row.fg, row.bg]) {
        const m = css.match(new RegExp(`${side.token}:\\s*(#[0-9a-fA-F]{6})`))
        expect(m?.[1].toLowerCase(), side.token).toBe(side.hex.toLowerCase())
      }
      expect(contrastRatio(row.fg.hex, row.bg.hex)).toBeGreaterThanOrEqual(row.role === 'text' ? 4.5 : 3)
    }
  })

  it('no production import of fixtures', () => {
    const files = [...walk(join(SRC, 'components')), ...walk(join(SRC, 'viz'))].concat(
      walk(join(SRC, 'pages')).filter((f) => !f.replace(/\\/g, '/').includes('/pages/dev/')),
    )
    for (const f of files) {
      expect(readFileSync(f, 'utf8').includes('dev-fixtures/crossSportFixtures'), f).toBe(false)
    }
  })
})
