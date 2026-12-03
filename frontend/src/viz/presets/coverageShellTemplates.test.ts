import { describe, it, expect } from 'vitest'
import { buildPassRushScene, EDGE_YD, OFFENSE, world } from './passRushTemplate'
import {
  buildCoverageShell, COVERAGE_SHELL_KEYS, COVERAGE_SHELL_LABELS, DEFAULT_POS, SHELLS, isShellKey,
  type CoverageShell, type CoverageShellKey,
} from './coverageShellTemplates'
import type { MarkersLayer, VectorsLayer, Point } from '../core/types'
import { FIELD_WIDTH_YD } from '../surfaces/footballGeometry'

const VARIANTS = ['four', 'five_plus'] as const
const markers = (s: CoverageShell) => s.scene.layers.find((l) => l.id === 'markers') as MarkersLayer
const vectors = (s: CoverageShell) => s.scene.layers.find((l) => l.id === 'rush') as VectorsLayer
const isRusher = (s: CoverageShell, id: string) => vectors(s).items.some((v) => v.id === `R-${id}`)
const posOf = (s: CoverageShell, id: string): Point => markers(s).items.find((i) => i.id === id)!.at
const local = (p: Point) => ({ x: p.x - FIELD_WIDTH_YD / 2, y: p.y - 60 })

describe('coverageShellTemplates', () => {
  it('default spots match the phase 23 scene and every man target resolves', () => {
    const four = markers({ scene: buildPassRushScene('four') } as unknown as CoverageShell)
    for (const [id, [x, y]] of Object.entries(DEFAULT_POS)) {
      const p = four.items.find((i) => i.id === id)!.at
      expect(p).toEqual(world(x, y))
    }
    const offenseIds = new Set(OFFENSE.map((o) => o.id))
    for (const key of COVERAGE_SHELL_KEYS) {
      for (const role of Object.values(SHELLS[key].roles)) {
        if ('man' in role) expect(offenseIds.has(role.man)).toBe(true)
      }
    }
  })

  it('counts: 11v11, 4 or 5 vectors, 7 or 6 in coverage', () => {
    for (const key of COVERAGE_SHELL_KEYS) {
      for (const v of VARIANTS) {
        const s = buildCoverageShell(key, v)
        const m = markers(s).items
        expect(m.filter((i) => i.id.startsWith('O-'))).toHaveLength(11)
        expect(m.filter((i) => i.id.startsWith('D-'))).toHaveLength(11)
        expect(vectors(s).items).toHaveLength(v === 'four' ? 4 : 5)
        const cov = m.filter((i) => i.id.startsWith('D-') && !isRusher(s, i.id))
        expect(cov).toHaveLength(v === 'four' ? 7 : 6)
      }
    }
  })

  it('stability: only D-SLOT differs between variants', () => {
    for (const key of COVERAGE_SHELL_KEYS) {
      const a = buildCoverageShell(key, 'four')
      const b = buildCoverageShell(key, 'five_plus')
      expect(markers(b).items.map((i) => i.id)).toEqual(markers(a).items.map((i) => i.id))
      for (const item of markers(a).items) {
        if (item.id === 'D-SLOT') continue
        const other = markers(b).items.find((i) => i.id === item.id)!
        expect(other.at).toEqual(item.at)
        expect(other.group).toBe(item.group)
      }
      const slot = markers(b).items.find((i) => i.id === 'D-SLOT')!
      expect(local(slot.at)).toEqual({ x: -6.25, y: 2.5 })
      expect(slot.group).toBe('extra-rusher')
      const vec = vectors(b).items.find((i) => i.id === 'R-D-SLOT')!
      expect(local(vec.from)).toEqual({ x: -6.25, y: 2.5 })
      expect(local(vec.to)).toEqual({ x: -6.25, y: -2 })
      expect(vec.group).toBe('extra-rusher')
    }
  })

  it('roles: zones per shell', () => {
    const names = (k: CoverageShellKey) => buildCoverageShell(k, 'four').zones.filter((z) => z.deep).map((z) => z.name)
    expect(buildCoverageShell('cover-0', 'four').zones).toHaveLength(0)
    expect(names('cover-1')).toEqual(['Deep middle'])
    expect(buildCoverageShell('cover-1', 'four').zones).toHaveLength(1)
    expect(names('cover-2')).toEqual(['Deep half', 'Deep half'])
    expect(names('cover-3')).toEqual(['Deep third', 'Deep third', 'Deep third'])
    expect(names('cover-4')).toEqual(Array(4).fill('Deep quarter'))
    // provisional, owner review on /dev/viz (plan 13)
    expect(names('2-man')).toEqual(['Deep half', 'Deep half'])
    // provisional, owner review on /dev/viz (plan 13)
    expect([...names('cover-6')].sort()).toEqual(['Deep half', 'Deep quarter', 'Deep quarter'])
    // provisional, owner review on /dev/viz (plan 13)
    expect(names('cover-9')).toEqual(['Deep half', 'Deep half'])
    for (const key of COVERAGE_SHELL_KEYS) {
      for (const z of buildCoverageShell(key, 'four').zones) {
        if (z.deep) expect(z.name).not.toBeNull()
        else expect(z.name).toBeNull()
      }
    }
  })

  it('man lines: counts and endpoints', () => {
    const four: Record<CoverageShellKey, number> = {
      'cover-0': 5, 'cover-1': 5, 'cover-2': 0, '2-man': 5, 'cover-3': 0, 'cover-4': 0, 'cover-6': 0, 'cover-9': 1,
    }
    for (const key of COVERAGE_SHELL_KEYS) {
      const a = buildCoverageShell(key, 'four')
      const b = buildCoverageShell(key, 'five_plus')
      expect(a.manLines).toHaveLength(four[key])
      const slotHad = a.manLines.some((l) => l.defender === 'D-SLOT')
      expect(b.manLines).toHaveLength(four[key] - (slotHad ? 1 : 0))
      expect(b.manLines.some((l) => l.defender === 'D-SLOT')).toBe(false)
      for (const s of [a, b]) {
        for (const l of s.manLines) {
          expect(l.target.startsWith('O-')).toBe(true)
          expect(l.points[0]).toEqual(posOf(s, l.defender))
          expect(l.points[1]).toEqual(posOf(s, l.target))
        }
      }
    }
  })

  it('containment: zone defender inside its zone; five_plus drops the D-SLOT zone', () => {
    for (const key of COVERAGE_SHELL_KEYS) {
      const a = buildCoverageShell(key, 'four')
      for (const z of a.zones) {
        const xs = z.points.map((p) => p.x)
        const ys = z.points.map((p) => p.y)
        const d = posOf(a, z.defender)
        expect(d.x).toBeGreaterThanOrEqual(Math.min(...xs))
        expect(d.x).toBeLessThanOrEqual(Math.max(...xs))
        expect(d.y).toBeGreaterThanOrEqual(Math.min(...ys))
        expect(d.y).toBeLessThanOrEqual(Math.max(...ys))
      }
      const b = buildCoverageShell(key, 'five_plus')
      const slotHad = a.zones.some((z) => z.defender === 'D-SLOT')
      expect(b.zones.some((z) => z.defender === 'D-SLOT')).toBe(false)
      expect(b.zones).toHaveLength(a.zones.length - (slotHad ? 1 : 0))
    }
  })

  it('cover-0 has no deep zone; cover-1 has exactly one deep zone', () => {
    expect(buildCoverageShell('cover-0', 'four').zones.filter((z) => z.deep)).toHaveLength(0)
    expect(buildCoverageShell('cover-1', 'four').zones.filter((z) => z.deep)).toHaveLength(1)
  })

  it('is deterministic and ballLateral shifts everything together', () => {
    expect(buildCoverageShell('cover-3', 'four')).toEqual(buildCoverageShell('cover-3', 'four'))
    expect(buildCoverageShell('cover-3', 'four', { ballLateral: null })).toEqual(buildCoverageShell('cover-3', 'four'))
    expect(buildCoverageShell('cover-3', 'four', { ballLateral: Number.NaN })).toEqual(buildCoverageShell('cover-3', 'four'))
    const clamp = (x: number) => FIELD_WIDTH_YD / 2 + Math.max(-EDGE_YD, Math.min(EDGE_YD, x - FIELD_WIDTH_YD / 2 + 3))
    for (const key of COVERAGE_SHELL_KEYS) {
      const base = buildCoverageShell(key, 'five_plus')
      const sh = buildCoverageShell(key, 'five_plus', { ballLateral: 3 })
      for (const item of markers(sh).items) {
        const b = posOf(base, item.id)
        expect(item.at.x).toBeCloseTo(clamp(b.x), 9)
        expect(item.at.y).toBe(b.y)
      }
      expect(sh.zones.length).toBe(base.zones.length)
      sh.zones.forEach((z, i) => z.points.forEach((p, j) => {
        const b = base.zones[i].points[j]
        // outer corners are already clamped to +/-19.5 in the base, so only inner corners shift by the full amount
        if (Math.abs(b.x - FIELD_WIDTH_YD / 2) < EDGE_YD) expect(p.x).toBeCloseTo(clamp(b.x), 9)
        expect(Math.abs(p.x - FIELD_WIDTH_YD / 2)).toBeLessThanOrEqual(EDGE_YD + 1e-9)
        expect(p.y).toBe(b.y)
      }))
      sh.manLines.forEach((l, i) => l.points.forEach((p, j) => expect(p.x).toBeCloseTo(clamp(base.manLines[i].points[j].x), 9)))
      const ball = sh.scene.layers.find((l) => l.id === 'ball') as MarkersLayer
      expect(ball.items[0]).toMatchObject({ id: 'BALL', shape: 'dot', group: 'ball', label: 'Ball spot' })
      expect(ball.items[0].at).toEqual(world(3, -1.5))
      expect(base.scene.layers.find((l) => l.id === 'ball')).toBeUndefined()
    }
  })

  it('metadata: id, description, provenance, counts, labels', () => {
    for (const key of COVERAGE_SHELL_KEYS) {
      expect(isShellKey(key)).toBe(true)
      for (const v of VARIANTS) {
        const s = buildCoverageShell(key, v)
        const n = v === 'four' ? 4 : 5
        const cov = v === 'four' ? 7 : 6
        expect(s.scene.id).toBe(`coverage-${key}-${v}`)
        expect(s.scene.description).toBe(`${n} rushers, ${cov} in coverage: typical ${COVERAGE_SHELL_LABELS[key]} alignment, not tracked.`)
        expect(s.scene.provenance).toBe('illustrative')
        s.scene.layers.forEach((l) => expect(l.provenance).toBe('illustrative'))
        expect(s.counts).toEqual({ rushers: n, coverage: cov, total: 11 })
      }
    }
    expect(isShellKey('cover-5')).toBe(false)
    expect(COVERAGE_SHELL_LABELS['2-man']).toBe('2-Man')
  })
})

describe('phase 23 pass-rush scenes stay untouched', () => {
  it('buildPassRushScene output is unchanged', () => {
    expect(buildPassRushScene('four')).toMatchSnapshot()
    expect(buildPassRushScene('five_plus')).toMatchSnapshot()
    expect(buildPassRushScene('four', { ballLateral: 3 })).toMatchSnapshot()
  })
})
