// In-house flat-top hex binning. Pure, no React, no d3-hexbin.
// Fixed canonical grid so bins are comparable across players and panels.
import { COURT, COURT_BOUNDS, COURT_ZONE_REGIONS } from '../surfaces/courtGeometry'
import { NBA_SMALL_SAMPLE } from '../presets/nbaShotChart'
import { assignZone } from './zones'
import { prepareScatter } from './scatter'

/** Hex circumradius (center to vertex) in court feet. 2 ft gives roughly 100 cells on a half court. */
export const HEX_RADIUS_FT = 2.0
/** Grid origin. Anchored on the basket so bins are symmetric about it. */
export const HEX_ORIGIN = { x: 0, y: COURT.hoopY } as const

/** Smallest drawn radius in feet. The floor makes tiny bins look slightly larger than their area. */
const MIN_DRAW_RADIUS_FT = 0.4
const SQRT3 = Math.sqrt(3)

export interface HexPoint {
  x: number
  y: number
  made?: boolean
}

export interface HexBin {
  key: string
  q: number
  r: number
  fga: number
  made: number
  /** made / fga; fga is always above 0 so this is never null for a produced bin. */
  fgPct: number | null
  center: { x: number; y: number }
}

export interface HexbinResult {
  bins: HexBin[]
  dropped: number
  total: number
}

export interface AnnotatedHexBin extends HexBin {
  zone: string | null
  leaguePct: number | null
  /** Percentage points: (fgPct - leaguePct) * 100, unrounded. */
  deltaPts: number | null
  /** Stability flag (fga below NBA_SMALL_SAMPLE), not a significance test. */
  small: boolean
}

function cubeRound(qf: number, rf: number): { q: number; r: number } {
  const sf = -qf - rf
  let q = Math.round(qf)
  let r = Math.round(rf)
  const s = Math.round(sf)
  const dq = Math.abs(q - qf)
  const dr = Math.abs(r - rf)
  const ds = Math.abs(s - sf)
  // Reset the coordinate with the largest rounding error so q + r + s = 0.
  if (dq > dr && dq > ds) q = -r - s
  else if (dr > ds) r = -q - s
  return { q: q + 0, r: r + 0 } // + 0 normalises -0
}

function axialFor(x: number, y: number): { q: number; r: number } {
  const xp = x - HEX_ORIGIN.x
  const yp = y - HEX_ORIGIN.y
  const qf = ((2 / 3) * xp) / HEX_RADIUS_FT
  const rf = ((-1 / 3) * xp + (SQRT3 / 3) * yp) / HEX_RADIUS_FT
  return cubeRound(qf, rf)
}

export function hexKey(x: number, y: number): string {
  const { q, r } = axialFor(x, y)
  return `${q},${r}`
}

export function hexCenter(q: number, r: number): { x: number; y: number } {
  return {
    x: HEX_ORIGIN.x + 1.5 * HEX_RADIUS_FT * q,
    y: HEX_ORIGIN.y + HEX_RADIUS_FT * ((SQRT3 / 2) * q + SQRT3 * r),
  }
}

/** Six vertices of a flat-top hex at 0, 60, ... 300 degrees. */
export function hexVertices(center: { x: number; y: number }, radius: number): { x: number; y: number }[] {
  const out: { x: number; y: number }[] = []
  for (let i = 0; i < 6; i += 1) {
    const a = (Math.PI / 3) * i
    out.push({ x: center.x + radius * Math.cos(a), y: center.y + radius * Math.sin(a) })
  }
  return out
}

/**
 * Bin points on the canonical grid. Non-finite and out-of-court points are dropped and counted,
 * never clamped. Output is sorted by key so it never depends on input order.
 */
export function hexbin(points: readonly HexPoint[]): HexbinResult {
  const { kept, dropped } = prepareScatter(points, COURT_BOUNDS)
  const acc = new Map<string, { q: number; r: number; fga: number; made: number }>()
  for (const p of kept) {
    const { q, r } = axialFor(p.x, p.y)
    const key = `${q},${r}`
    let b = acc.get(key)
    if (!b) {
      b = { q, r, fga: 0, made: 0 }
      acc.set(key, b)
    }
    b.fga += 1
    if (p.made === true) b.made += 1
  }
  const bins: HexBin[] = Array.from(acc, ([key, b]) => ({
    key,
    q: b.q,
    r: b.r,
    fga: b.fga,
    made: b.made,
    fgPct: b.fga > 0 ? b.made / b.fga : null,
    center: hexCenter(b.q, b.r),
  })).sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0))
  return { bins, dropped, total: points.length }
}

/**
 * Drawn radius in feet: max(0.4, 0.95 * R * sqrt(fga / nmax)). Area is proportional to volume,
 * and 0.95 keeps neighbours from touching. Panels being compared must share one nmax.
 */
export function hexRadiusFor(fga: number, nmax: number): number {
  if (!(fga > 0) || !(nmax > 0)) return MIN_DRAW_RADIUS_FT
  const r = 0.95 * HEX_RADIUS_FT * Math.sqrt(Math.min(fga, nmax) / nmax)
  return Math.max(MIN_DRAW_RADIUS_FT, r)
}

export function sharedMaxShots(...binLists: readonly (readonly { fga: number }[])[]): number {
  let m = 0
  for (const list of binLists) for (const b of list) if (b.fga > m) m = b.fga
  return m
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))

/** Attach the zone of each hex center (clamped into the court) and its league comparison. */
export function annotateHexZones(
  bins: readonly HexBin[],
  leagueByZone: ReadonlyMap<string, number | null>,
): AnnotatedHexBin[] {
  return bins.map((b) => {
    const c = {
      x: clamp(b.center.x, COURT_BOUNDS.xmin, COURT_BOUNDS.xmax),
      y: clamp(b.center.y, COURT_BOUNDS.ymin, COURT_BOUNDS.ymax),
    }
    const zone = assignZone(c, COURT_ZONE_REGIONS)
    const raw = zone === null ? undefined : leagueByZone.get(zone)
    const leaguePct = typeof raw === 'number' && Number.isFinite(raw) ? raw : null
    const deltaPts = leaguePct !== null && b.fgPct !== null ? (b.fgPct - leaguePct) * 100 : null
    return { ...b, zone, leaguePct, deltaPts, small: b.fga < NBA_SMALL_SAMPLE }
  })
}
