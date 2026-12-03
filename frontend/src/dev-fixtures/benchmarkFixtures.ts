// Synthetic benchmark data for the dev playground and tests only, never imported by production code.
// Shots are generated directly in canonical court feet (inside COURT_BOUNDS), not tenths of feet.
import { COURT_BOUNDS } from '../viz/surfaces/courtGeometry'

export interface BenchmarkShot {
  x: number
  y: number
  made: boolean
}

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

/** Clustered mixture (rim, mid-range, wings, scattered) so hex and density do real work. */
export function benchmarkEvents(n: number, seed: number): BenchmarkShot[] {
  const r = rng(seed)
  const g = () => (r() + r() + r() - 1.5) / 1.5
  const { xmin, xmax, ymin, ymax } = COURT_BOUNDS
  const out: BenchmarkShot[] = []
  for (let i = 0; i < n; i += 1) {
    const u = r()
    let x: number
    let y: number
    if (u < 0.4) { x = g() * 6; y = 5 + g() * 6 }
    else if (u < 0.65) { x = 9 * (r() < 0.5 ? -1 : 1) + g() * 5; y = 13 + g() * 8 }
    else if (u < 0.85) { x = 18 * (r() < 0.5 ? -1 : 1) + g() * 6; y = 24 + g() * 8 }
    else { x = g() * 24; y = 20 + g() * 20 }
    out.push({ x: clamp(x, xmin, xmax), y: clamp(y, ymin, ymax), made: r() < 0.46 })
  }
  return out
}
