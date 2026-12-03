// Synthetic fixtures for the cross-sport playground sections. Imported only by tests and the dev
// playground, never by production code. Everything here is deterministic (seeded LCG).
import type { ShotPoint, ShotZone } from '../api/nbaAnalytics'
import { DIAMOND_BOUNDS, BASES, MOUND, type Point } from '../viz'

/** Seeded linear congruential generator (Numerical Recipes constants). */
function lcg(seed: number): () => number {
  let s = seed >>> 0
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0
    return s / 4294967296
  }
}

const zone = (name: string, fgm: number, fga: number, league: number | null, delta: number | null): ShotZone => ({
  zone: name,
  fgm,
  fga,
  pct: fga > 0 ? fgm / fga : 0,
  league_pct: league,
  delta,
})

/** Six drawable zones plus Backcourt, one per UI-SPEC state. */
export function makeCourtZonesFixture(): ShotZone[] {
  return [
    zone('Restricted Area', 90, 140, 0.564, 0.08), // above league
    zone('In The Paint (Non-RA)', 0, 0, 0.42, null), // empty, not shaded
    zone('Mid-Range', 60, 160, 0.44, -0.04), // below league
    zone('Left Corner 3', 5, 12, 0.38, 0.03), // small sample
    zone('Right Corner 3', 40, 100, null, null), // no league figure
    zone('Above the Break 3', 110, 300, 0.36, 0.02), // above league
    zone('Backcourt', 0, 1, null, null),
  ]
}

/** Shot points in tenths of feet, basket at the origin (the API source frame). */
export function makeShotPoints(kind: 'sparse' | 'dense'): ShotPoint[] {
  if (kind === 'sparse') {
    // Twelve fixed points over three zones: paint, mid-range and above the break.
    const anchors: Array<[number, number]> = [[0, 20], [30, 40], [-20, 60], [0, 120], [80, 130], [-90, 140], [0, 260], [150, 240], [-180, 220], [10, 300], [-20, 280], [200, 20]]
    return anchors.map(([x, y], i) => ({ x, y, made: i % 3 === 0 }))
  }
  const r = lcg(2024)
  const out: ShotPoint[] = []
  for (let i = 0; i < 2500; i += 1) {
    // x -240..240, y -40..400 tenths of feet: all inside the court, spread over every zone.
    const x = Math.round(-240 + r() * 480)
    const y = Math.round(-40 + r() * 440)
    out.push({ x, y, made: r() < 0.45 })
  }
  return out
}

export interface Pitch extends Point {
  inZone: boolean
}

const ZONE_X = 0.7083
export const pitchInZone = (x: number, z: number): boolean => Math.abs(x) <= ZONE_X && z >= 1.5 && z <= 3.5

export function makePitches(kind: 'empty' | 'sparse' | 'dense'): Pitch[] {
  const n = kind === 'empty' ? 0 : kind === 'sparse' ? 12 : 60
  const r = lcg(kind === 'dense' ? 99 : 5)
  return Array.from({ length: n }, () => {
    const x = Math.round((-1.5 + r() * 3) * 1000) / 1000
    const z = Math.round((0.2 + r() * 4.3) * 1000) / 1000
    return { x, y: z, inZone: pitchInZone(x, z) }
  })
}

/** Six markers in diamond feet: three bases, the mound and two fielders. */
export function makeDiamondMarkers(): Point[] {
  return [
    { x: BASES.first.x, y: BASES.first.y },
    { x: BASES.second.x, y: BASES.second.y },
    { x: BASES.third.x, y: BASES.third.y },
    { x: MOUND.x, y: MOUND.y },
    { x: -60, y: 150 },
    { x: 70, y: 120 },
  ].filter((p) =>
    p.x >= DIAMOND_BOUNDS.xmin && p.x <= DIAMOND_BOUNDS.xmax && p.y >= DIAMOND_BOUNDS.ymin && p.y <= DIAMOND_BOUNDS.ymax,
  )
}

export interface ContrastRow {
  label: string
  role: 'text' | 'mark'
  fg: { token: string; hex: string }
  bg: { token: string; hex: string }
}

const T = (token: string, hex: string) => ({ token, hex })
const INK = T('--viz-court-ink', '#1a1208')
const LINE = T('--viz-court-line', '#3b2a1a')
const WOOD = T('--viz-wood', '#e3c08d')
const PAINT = T('--viz-paint', '#c28e4f')
const HALO = T('--viz-court-halo', '#f6e7c8')

export const CONTRAST_BOARD: readonly ContrastRow[] = [
  { label: 'Court text on wood', role: 'text', fg: INK, bg: WOOD },
  { label: 'Court text on paint', role: 'text', fg: INK, bg: PAINT },
  { label: 'Court text on halo', role: 'text', fg: INK, bg: HALO },
  { label: 'Court lines on wood', role: 'mark', fg: LINE, bg: WOOD },
  { label: 'Court lines on paint', role: 'mark', fg: LINE, bg: PAINT },
  { label: 'Made shot on wood', role: 'mark', fg: T('--viz-make', '#0a3558'), bg: WOOD },
  { label: 'Missed shot on wood', role: 'mark', fg: T('--viz-miss', '#6b1a0d'), bg: WOOD },
  { label: 'Made shot on paint', role: 'mark', fg: T('--viz-make', '#0a3558'), bg: PAINT },
  { label: 'Missed shot on paint', role: 'mark', fg: T('--viz-miss', '#6b1a0d'), bg: PAINT },
]
