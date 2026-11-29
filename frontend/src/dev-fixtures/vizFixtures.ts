// Synthetic fixture. Imported only by tests and the dev playground, never by production code.
import type { Layer, MarkerShape, Point, Scene } from '../viz'
import type { LegendEntry } from '../viz'

export type SampleKind = 'empty' | 'sparse' | 'dense'
export const SAMPLE_KINDS: readonly SampleKind[] = ['empty', 'sparse', 'dense']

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

// Region inside both the full field and the local viewport (losY 60, 8 behind, 20 ahead).
const REGION = { xmin: 4, xmax: 49, ymin: 54, ymax: 78 }
const SHAPES: MarkerShape[] = ['circle', 'cross', 'dot']

function count(kind: SampleKind, sparse: number, dense: number): number {
  return kind === 'empty' ? 0 : kind === 'sparse' ? sparse : dense
}

function point(r: () => number, region = REGION): Point {
  return {
    x: region.xmin + r() * (region.xmax - region.xmin),
    y: region.ymin + r() * (region.ymax - region.ymin),
  }
}

export function makeSample(kind: SampleKind): Scene {
  const r = rng(kind === 'dense' ? 7 : 3)
  const nMarkers = count(kind, 3, 160)
  const nVectors = count(kind, 2, 100)
  const nZones = count(kind, 1, 40)
  const layers: Layer[] = []
  if (nMarkers > 0) {
    layers.push({
      id: 'markers', type: 'markers', provenance: 'illustrative',
      items: Array.from({ length: nMarkers }, (_, i) => ({ id: `m${i}`, at: point(r), shape: SHAPES[i % 3] })),
    })
  }
  if (nVectors > 0) {
    layers.push({
      id: 'vectors', type: 'vectors', provenance: 'illustrative',
      items: Array.from({ length: nVectors }, (_, i) => {
        const from = point(r)
        return { id: `v${i}`, from, to: { x: Math.min(49, from.x + 3), y: Math.min(78, from.y + 2) } }
      }),
    })
  }
  if (nZones > 0) {
    layers.push({
      id: 'zones', type: 'zones', provenance: 'illustrative',
      items: Array.from({ length: nZones }, (_, i) => {
        const p = point(r, { xmin: 4, xmax: 45, ymin: 54, ymax: 75 })
        return {
          id: `z${i}`,
          polygon: [p, { x: p.x + 3, y: p.y }, { x: p.x + 3, y: p.y + 2 }, { x: p.x, y: p.y + 2 }],
          value: r(),
          count: 10,
        }
      }),
    })
  }
  return {
    id: `viz-sample-${kind}`,
    surface: 'football',
    provenance: 'illustrative',
    title: `Synthetic ${kind} sample`,
    description: `Synthetic fixture with ${nMarkers} markers, ${nVectors} arrows and ${nZones} zones`,
    bounds: { xmin: 0, xmax: 53.3, ymin: 0, ymax: 120 },
    viewport: { xmin: 0, xmax: 53.3, ymin: 52, ymax: 80 },
    layers,
  }
}

export interface PrimitiveSample {
  markers: { at: Point; shape: MarkerShape }[]
  arrows: { from: Point; to: Point }[]
  paths: Point[][]
  polygons: Point[][]
  annotations: { at: Point; text: string }[]
  legend: LegendEntry[]
}

export function makePrimitiveSample(kind: SampleKind): PrimitiveSample {
  const r = rng(kind === 'dense' ? 11 : 5)
  const markers = Array.from({ length: count(kind, 3, 30) }, (_, i) => ({ at: point(r), shape: SHAPES[i % 3] }))
  const arrows = Array.from({ length: count(kind, 3, 30) }, () => {
    const from = point(r)
    return { from, to: { x: Math.min(49, from.x + 4), y: Math.min(78, from.y + 3) } }
  })
  const paths = Array.from({ length: count(kind, 2, 10) }, () => {
    const a = point(r)
    return [a, { x: a.x + 2, y: a.y + 3 }, { x: a.x + 5, y: a.y + 4 }]
  })
  const polygons = Array.from({ length: count(kind, 1, 15) }, () => {
    const p = point(r, { xmin: 4, xmax: 44, ymin: 54, ymax: 74 })
    return [p, { x: p.x + 4, y: p.y }, { x: p.x + 2, y: p.y + 3 }]
  })
  const annotations = Array.from({ length: count(kind, 2, 8) }, (_, i) => ({ at: point(r), text: `Note ${i + 1}` }))
  const tones = ['primary', 'secondary', 'muted'] as const
  const legend: LegendEntry[] = Array.from({ length: count(kind, 1, 6) }, (_, i) => ({
    label: `Entry ${i + 1}`,
    shape: SHAPES[i % 3],
    tone: tones[i % 3],
  }))
  return { markers, arrows, paths, polygons, annotations, legend }
}
