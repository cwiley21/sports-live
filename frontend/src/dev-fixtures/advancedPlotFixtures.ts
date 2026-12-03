// Synthetic data for tests and the dev playground only, never imported by production code.
import type { ShotPoint } from '../api/nbaAnalytics'

/** Seeded generator (mulberry32). Deterministic, never unseeded. */
function rng(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))

/** Approximately normal (sum of three uniforms), centered on c with spread s. Output is in tenths of feet. */
function cluster(r: () => number, cx: number, cy: number, sx: number, sy: number): { x: number; y: number } {
  const g = () => (r() + r() + r() - 1.5) / 1.5
  return { x: clamp(Math.round(cx + g() * sx), -240, 240), y: clamp(Math.round(cy + g() * sy), -40, 400) }
}

/** Dense sample: a paint-heavy mixture so the density bands have structure. Shots in source tenths of feet. */
function makeDense(seed: number, hotX: number): ShotPoint[] {
  const r = rng(seed)
  const out: ShotPoint[] = []
  for (let i = 0; i < 2500; i += 1) {
    const u = r()
    const c =
      u < 0.4 ? cluster(r, 0, 30, 60, 60)
      : u < 0.65 ? cluster(r, hotX, 130, 90, 80)
      : u < 0.85 ? cluster(r, hotX * 2, 260, 120, 80)
      : cluster(r, 0, 180, 240, 220)
    out.push({ x: c.x, y: c.y, made: r() < 0.46 })
  }
  return out
}

const sparse = (): ShotPoint[] => {
  const r = rng(5)
  return Array.from({ length: 12 }, (_, i) => {
    const c = cluster(r, 0, 120, 200, 200)
    return { x: c.x, y: c.y, made: i % 3 === 0 }
  })
}

/** Five valid shots mixed with ten that the pipeline must drop. */
const invalid = (): ShotPoint[] => {
  const valid: ShotPoint[] = [
    { x: 0, y: 30, made: true }, { x: 40, y: 80, made: false }, { x: -60, y: 120, made: true },
    { x: 100, y: 200, made: false }, { x: -150, y: 250, made: true },
  ]
  const bad = [
    { x: NaN, y: 50, made: true }, { x: 10, y: Infinity, made: false }, { x: -Infinity, y: 20, made: true },
    { x: null, y: 40, made: true }, { x: 30, y: null, made: false }, { x: 2000, y: 100, made: true },
    { x: 0, y: 3000, made: false }, { x: -900, y: 100, made: true }, { x: 50, y: -500, made: false },
    { x: 20, y: 60, made: null },
  ] as unknown as ShotPoint[]
  return [...valid.slice(0, 2), ...bad.slice(0, 5), ...valid.slice(2), ...bad.slice(5)]
}

export const INVALID_VALID_COUNT = 5

export type HexSampleKey = 'empty' | 'sparse' | 'identical' | 'dense' | 'invalid'
export const HEX_SAMPLE_KEYS: readonly HexSampleKey[] = ['empty', 'sparse', 'identical', 'dense', 'invalid']

export function makeHexSamples(): Record<HexSampleKey, ShotPoint[]> {
  return {
    empty: [],
    sparse: sparse(),
    identical: Array.from({ length: 40 }, (_, i) => ({ x: 0, y: 100, made: i % 2 === 0 })),
    dense: makeDense(2024, 40),
    invalid: invalid(),
  }
}

export const HEX_SAMPLES: Record<HexSampleKey, ShotPoint[]> = makeHexSamples()

/** A second dense sample (different seed and hot side) used as the league side of the comparison. */
export const HEX_LEAGUE_SAMPLE: ShotPoint[] = makeDense(77, -60)
