import { describe, it, expect } from 'vitest'
import type { ShotPoint, ShotZone } from '../../api/nbaAnalytics'
import { validateSceneSpec } from '../core/sceneSpec'
import type { HexLayerSpec, PointsLayerSpec, ZoneLayerSpec } from '../core/sceneSpec'
import { annotateHexZones, hexbin } from '../plots/hexbin'
import { NBA_SMALL_SAMPLE, NBA_ZONE_SHAPES, prepareNbaShots, zoneOpacity, zoneTone } from './nbaShotChart'
import { buildNbaScene, buildNbaZoneCells } from './nbaShotScene'
import type { ZoneLinesFor } from './nbaShotScene'

const z = (zone: string, fga: number, fgm: number, delta: number | null): ShotZone => ({
  zone,
  fga,
  fgm,
  pct: fga ? fgm / fga : 0,
  league_pct: delta === null ? null : 0.4,
  delta,
})
const ZONES: ShotZone[] = [
  z('Above the Break 3', 90, 33, 0.03),
  z('Restricted Area', 120, 78, 0.04),
  z('Mid-Range', 100, 45, 0.05),
  z('In The Paint (Non-RA)', 60, 24, -0.02),
  z('Right Corner 3', 25, 9, null),
  z('Left Corner 3', 30, 12, 0.01),
  z('Backcourt', 1, 0, null),
  z('Mid-Range', 0, 0, 0.1),
]
const pt = (x: number, y: number, made: boolean): ShotPoint => ({ x, y, made })
const many = (x: number, y: number, n: number, made: number): ShotPoint[] => Array.from({ length: n }, (_, i) => pt(x, y, i < made))
const POINTS = [pt(0, 50, true), pt(100, 120, false), pt(-100, 200, true), pt(9000, 9000, true)]
const HEX_POINTS = [...many(0, 0, 25, 15), ...many(0, 150, 3, 1), ...many(230, 0, 4, 2), pt(9000, 9000, true)]
const linesFor: ZoneLinesFor = (shape, zone, small) => [
  ...shape.label.nameLines.map((text) => ({ kind: 'name' as const, text })),
  { kind: 'value' as const, text: String(zone.pct), italic: small },
]
const hexOf = (pts: ShotPoint[]) => {
  const prepared = prepareNbaShots(pts)
  const league = new Map<string, number | null>(ZONES.map((s) => [s.zone, s.league_pct]))
  return { prepared, bins: annotateHexZones(hexbin(prepared.drawn).bins, league) }
}

describe('buildNbaZoneCells', () => {
  const cells = buildNbaZoneCells(ZONES, linesFor)
  it('skips fga < 1 and unknown shapes, ordered by NBA_ZONE_SHAPES', () => {
    expect(cells.map((c) => c.id)).toEqual(NBA_ZONE_SHAPES.map((s) => s.zone))
    expect(cells.some((c) => c.id === 'Backcourt')).toBe(false)
  })
  it('tone and opacity come from the league delta, with no highlighted field', () => {
    for (const c of cells) {
      const src = ZONES.find((s) => s.zone === c.id && s.fga >= 1)!
      expect(c.tone).toBe(zoneTone(src.delta))
      expect(c.opacity).toBe(zoneOpacity(src.delta))
      expect('highlighted' in c).toBe(false)
    }
  })
  it('uses the shape label geometry and supplied lines; marks small samples', () => {
    const corner = cells.find((c) => c.id === 'Right Corner 3')!
    expect(corner.label?.anchor).toBe('start')
    expect(corner.label?.lines.at(-1)).toMatchObject({ kind: 'value', italic: 25 < NBA_SMALL_SAMPLE })
    const ra = cells.find((c) => c.id === 'Restricted Area')!
    expect(ra.label?.lines.at(-1)).toMatchObject({ italic: false })
  })
})

describe('buildNbaScene', () => {
  it('zones view: zone layer plus zones legend, validates', () => {
    const { prepared, bins } = hexOf([])
    const s = buildNbaScene({ view: 'zones', zones: ZONES, linesFor, prepared, hex: { bins, nmax: 1 } })
    expect(s.surface).toBe('basketball')
    expect(s.layers.map((l) => l.type)).toEqual(['zone', 'legend'])
    expect(s.layers[1]).toEqual({ type: 'legend', variant: 'zones' })
    expect((s.layers[0] as ZoneLayerSpec).cells).toHaveLength(6)
    expect(validateSceneSpec(s)).toBe(s)
  })
  it('points view: makes primary, misses secondary; out-of-court shot is dropped and validates', () => {
    const { prepared, bins } = hexOf(POINTS)
    const s = buildNbaScene({ view: 'points', zones: ZONES, linesFor, prepared, hex: { bins, nmax: 1 } })
    const l = s.layers[0] as PointsLayerSpec
    expect(l.primary).toHaveLength(2)
    expect(l.secondary).toHaveLength(1)
    expect([...l.primary, ...l.secondary].some((p) => p.x > 100)).toBe(false)
    expect(s.layers[1]).toEqual({ type: 'legend', variant: 'points' })
    expect(validateSceneSpec(s)).toBe(s)
  })
  it('hex view: nmax and minSample reach the layer unchanged; legend carries nmax', () => {
    const { prepared, bins } = hexOf(HEX_POINTS)
    const s = buildNbaScene({ view: 'hex', zones: ZONES, linesFor, prepared, hex: { bins, nmax: 77 } })
    const h = s.layers[0] as HexLayerSpec
    expect(h.bins).toBe(bins)
    expect(h.nmax).toBe(77)
    expect(h.minSample).toBe(NBA_SMALL_SAMPLE)
    expect(s.layers[1]).toEqual({ type: 'legend', variant: 'hex', nmax: 77 })
    expect(validateSceneSpec(s)).toBe(s)
  })
})
