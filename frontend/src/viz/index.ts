// Public API of the viz engine. Production code imports only through this index.
//
// Orientation: createProjection and FootballField take orientation: 'portrait' | 'landscape'
// (default 'portrait'). Landscape is a quarter-turn clockwise rotation done in the projection
// (not a CSS transform): world y (field length) runs left to right, world x runs top to bottom,
// end zones sit left and right, scale stays uniform, and project/unproject/clientToWorld remain
// exact inverses. Yard numbers and labels stay upright. The viewBox is the rotated size
// (full field: 1220 x 553.3 with padding 10), so cap the width in CSS (e.g. max-width 640px with
// width 100%) rather than setting SVG width/height. Reuse it for wide views such as the drive chart.
// Local viewports accept lateralYd to crop to +/- N yd around the field center.
export * from './core/types'
export { createProjection, clientToWorld } from './core/projection'
export type { Projection } from './core/projection'
export { validateScene } from './core/validation'
export { sanitizeId, svgUrlRef } from './core/ids'

export { FootballField, FieldProjectionContext } from './surfaces/FootballField'
export type { FootballFieldProps } from './surfaces/FootballField'
export {
  fieldBounds,
  yardLineYs,
  yardLineLabel,
  FIELD_WIDTH_YD,
  FIELD_LENGTH_YD,
  END_ZONE_YD,
  HASH_FROM_SIDELINE_YD,
  HASH_LEFT_X,
  HASH_RIGHT_X,
  HASH_TICK_LENGTH_YD,
  YARD_LINE_STEP_YD,
} from './surfaces/footballGeometry'
export type { FieldViewport } from './surfaces/footballGeometry'

export { Marker, MarkerShapeGlyph } from './primitives/Marker'
export type { MarkerProps, Tone } from './primitives/Marker'
export { Arrow } from './primitives/Arrow'
export type { ArrowProps } from './primitives/Arrow'
export { Path } from './primitives/Path'
export type { PathProps } from './primitives/Path'
export { Polygon } from './primitives/Polygon'
export type { PolygonProps } from './primitives/Polygon'
export { Annotation } from './primitives/Annotation'
export type { AnnotationProps } from './primitives/Annotation'
export { Legend } from './primitives/Legend'
export type { LegendEntry, LegendProps } from './primitives/Legend'
export { LayerStack } from './primitives/LayerStack'
export type { LayerStackProps } from './primitives/LayerStack'

export { ComparisonLayout, ComparisonPanel, panelLabelSize } from './layouts/ComparisonPanel'
export type { ComparisonPanelProps } from './layouts/ComparisonPanel'
export { buildPassRushScene, PASS_RUSH_VIEWPORT, PASS_RUSH_COUNTS, PASS_RUSH_LEGEND, PASS_RUSH_CAPTION_B } from './presets/passRushTemplate'
