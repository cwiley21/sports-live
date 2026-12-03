// Scene contract (spec section 5). Pure types; no runtime deps.

export type Provenance = 'observed' | 'derived' | 'illustrative'
export interface Point { x: number; y: number }
export interface Bounds { xmin: number; xmax: number; ymin: number; ymax: number }
export type Surface = 'football' | 'basketball' | 'baseball' | 'strike-zone'
export type MarkerShape = 'circle' | 'cross' | 'dot'

/** Padding in viewBox units; a number applies to all sides. */
export interface Padding { top: number; right: number; bottom: number; left: number }
/** Crop is a world-space sub-rectangle of the bounds. */
export type Crop = Bounds

export interface ProjectionOptions {
  bounds: Bounds
  width: number
  height: number
  padding?: number | Padding
  crop?: Crop
  /**
   * Reflect x about the center of the EFFECTIVE extent: the crop when one is
   * given, otherwise the bounds (offense direction). With a crop, the cropped
   * window mirrors in place, so the visible region never moves.
   */
  mirrorX?: boolean
  /**
   * 'portrait' (default): world x runs left to right, world y runs bottom to top.
   * 'landscape': the field is rotated a quarter turn clockwise, so world y (the
   * field length) runs left to right and world x runs top to bottom. It is a pure
   * rotation (uniform scale, no reflection) applied in the projection, so project
   * and unproject stay exact inverses. width/height are the OUTPUT viewBox size.
   */
  orientation?: 'portrait' | 'landscape'
  /**
   * Portrait only: world y grows downward on screen (baseline-at-top views such
   * as the NBA half court, viewer looking from half court toward the basket).
   * +x still runs left to right. Throws when combined with landscape.
   */
  flipY?: boolean
}

export interface Metric {
  label: string
  value: number | null
  unit: string
  numerator?: number | null
  denominator?: number | null
  sampleSize?: number | null
}

export interface ScatterItem {
  id: string
  at: Point
  value?: number | null
  weight?: number | null
  outcome?: string | null
}

interface LayerBase { id: string; provenance: Provenance }

export interface MarkersLayer extends LayerBase {
  type: 'markers'
  items: { id: string; at: Point; shape: MarkerShape; label?: string; group?: string }[]
}
export interface VectorsLayer extends LayerBase {
  type: 'vectors'
  items: { id: string; from: Point; to: Point; group?: string; dashed?: boolean }[]
}
export interface ScatterLayer extends LayerBase { type: 'scatter'; items: ScatterItem[] }
export interface ZonesLayer extends LayerBase {
  type: 'zones'
  items: { id: string; polygon: Point[]; value: number | null; count: number }[]
}
// hexbin and density are type-only for now (no rendering until phase 26).
export interface HexbinLayer extends LayerBase { type: 'hexbin'; radius: number; items: ScatterItem[] }
export interface DensityLayer extends LayerBase { type: 'density'; bandwidth: number; items: ScatterItem[] }

export type Layer =
  | MarkersLayer
  | VectorsLayer
  | ScatterLayer
  | ZonesLayer
  | HexbinLayer
  | DensityLayer

export interface Scene {
  id: string
  surface: Surface
  provenance: Provenance
  title: string
  description: string
  bounds: Bounds
  /** Visible sub-region; exclusions are judged against it when present. */
  viewport?: Bounds
  layers: Layer[]
  metrics?: Metric[]
  sourceLabel?: string
}

/** Fixed render order, bottom to top (distinct from data layer types). */
export const LAYER_ORDER = [
  'surface', 'zone', 'density', 'path', 'vector', 'marker', 'annotation', 'highlight',
] as const
export type LayerName = (typeof LAYER_ORDER)[number]
/** Layers a primitive can target. 'surface' is drawn by the field itself. */
export type RenderLayer = Exclude<LayerName, 'surface'>

export const DATA_LAYER_TO_RENDER_LAYER: Readonly<Record<Layer['type'], RenderLayer>> = {
  markers: 'marker',
  vectors: 'vector',
  scatter: 'marker',
  zones: 'zone',
  hexbin: 'density',
  density: 'density',
}

export interface ValidationResult {
  ok: boolean
  errors: string[]
  /** One entry per offending point (e.g. 'at', 'from', 'polygon[2]'); the whole item is excluded. */
  exclusions: { layerId: string; itemId: string; reason: string; point: string }[]
}
