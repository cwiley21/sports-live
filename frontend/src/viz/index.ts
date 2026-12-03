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
export { HexUnderlay, HexHighlight } from './plots/HexPlot'
export type { HexUnderlayProps, HexHighlightProps } from './plots/HexPlot'
export { Legend } from './primitives/Legend'
export type { LegendEntry, LegendProps } from './primitives/Legend'
export { LayerStack } from './primitives/LayerStack'
export type { LayerStackProps } from './primitives/LayerStack'

export { ComparisonLayout, ComparisonPanel, panelLabelSize } from './layouts/ComparisonPanel'
export type { ComparisonPanelProps } from './layouts/ComparisonPanel'
export { buildPassRushScene, PASS_RUSH_VIEWPORT, PASS_RUSH_COUNTS, PASS_RUSH_LEGEND, PASS_RUSH_CAPTION_A, PASS_RUSH_CAPTION_B } from './presets/passRushTemplate'

// Fixed geometry templates for the NFL field views (throw zones, run gaps, route tree).
export {
  THROW_ZONE_VIEWPORT, RUN_GAP_VIEWPORT, ROUTE_TREE_VIEWPORT, FIELD_VIEW_DEPTH_BANDS, FIELD_VIEW_LANES, ZONE_RECTS, zoneRect,
  GAP_POINTS, RUN_GAP_ORIGIN, ROUTE_STEM, GENERIC_ROUTE, ROUTE_TEMPLATES, routeTemplateFor, ballSpotX, localLateral,
  world as fieldViewWorld,
} from './presets/fieldViewTemplates'
export type { DepthBandKey, FieldViewDepthBand, LaneKey, FieldViewLane, ZoneRect, GapKey, Hash as FieldViewHash } from './presets/fieldViewTemplates'

// Plots: shared, sport-neutral zone and scatter logic and renderers.
export { assignZone, assignZones, aggregateZones, fromGroupedZones, isSmallSample } from './plots/zones'
export type { ZoneRegion, ZoneStat } from './plots/zones'
export { prepareScatter } from './plots/scatter'
export {
  hexbin, HEX_RADIUS_FT, HEX_ORIGIN, hexRadiusFor, sharedMaxShots, annotateHexZones, hexVertices, hexCenter, hexKey,
} from './plots/hexbin'
export type { HexPoint, HexBin, HexbinResult, AnnotatedHexBin } from './plots/hexbin'
export { ZoneFills, ZoneLabels, ZonePlot } from './plots/ZonePlot'
export type { ZoneCell, ZoneLabelSpec, ZoneLabelUnits, ZoneLineKind, ZoneFillsProps, ZoneLabelsProps, ZonePlotProps } from './plots/ZonePlot'
export { ScatterPlot } from './plots/ScatterPlot'
export type { ScatterPlotProps } from './plots/ScatterPlot'

// Scene registry: plain-data scene specs, validation and the production layer renderers.
export { SceneSpecError, validateSceneSpec, PRODUCTION_LAYER_TYPES, PRODUCTION_SURFACES } from './core/sceneSpec'
export type { SceneSpec, LayerSpec, SpecSurface, ProductionLayerType, SceneSpecErrorDetail, ExtraLayerValidators } from './core/sceneSpec'
export { renderScene, PRODUCTION_RENDERERS } from './plots/sceneRegistry'
export type { SceneRenderContext, SceneSlots, LayerRenderer, LayerRendererMap } from './plots/sceneRegistry'
export { buildNbaScene } from './presets/nbaShotScene'
export type { ShotView, NbaSceneInput, ZoneLinesFor } from './presets/nbaShotScene'

// Basketball court surface (verified NBA half-court geometry) and the width hook.
export { BasketballCourt, COURT_PROVENANCE } from './surfaces/BasketballCourt'
export type { BasketballCourtProps } from './surfaces/BasketballCourt'
export { COURT, COURT_BOUNDS, COURT_LINES, COURT_ZONE_REGIONS, CORNER_JOIN_Y } from './surfaces/courtGeometry'
export { useMeasuredWidth } from './core/useMeasuredWidth'

// Shared scales (sequential, diverging, categorical) and the stability flag.
export {
  createSequentialScale, createDivergingScale, createCategoricalScale, MISSING, isUnstableRate, DEFAULT_SEQUENTIAL_FRACTIONS,
} from './core/scales'
export type {
  ScaleStyle, ScaleLegendEntry, ScaleKind, SequentialScale, DivergingScale, CategoricalScale, CategoricalEntry,
} from './core/scales'

// Baseball surfaces (illustrative fixtures, playground only).
export { StrikeZone, STRIKEZONE_PROVENANCE } from './surfaces/StrikeZone'
export type { StrikeZoneProps } from './surfaces/StrikeZone'
export { BaseballDiamond, DIAMOND_PROVENANCE } from './surfaces/BaseballDiamond'
export type { BaseballDiamondProps } from './surfaces/BaseballDiamond'
export { PLATE_WIDTH_FT, ZONE_BOX, STRIKEZONE_BOUNDS, STRIKEZONE_VIEWBOX } from './surfaces/strikeZoneGeometry'
export { BASE_DISTANCE_FT, BASES, MOUND, FOUL_LINE_FT, DIAMOND_BOUNDS, DIAMOND_VIEWBOX } from './surfaces/diamondGeometry'

// NBA shot chart adapter (source tenths of feet to canonical court feet, zone shapes and stats).
export {
  MAX_DRAWN_POINTS,
  BEST_ZONE_MIN_ATTEMPTS,
  NBA_SMALL_SAMPLE,
  HOOP_FROM_BASELINE_FT,
  NBA_ZONE_SHAPES,
  nbaZoneShape,
  sourceToCourt,
  prepareNbaShots,
  zoneOpacity,
  zoneTone,
  bestShotZone,
  totalAttempts,
  nbaZoneStats,
  nbaShotsToZoneStats,
} from './presets/nbaShotChart'
export type { CourtShot, PreparedNbaShots, NbaZoneShape, NbaZoneLabelSpec } from './presets/nbaShotChart'

// NFL depth-band adapter (headless; shares the zone code with the NBA chart).
export { NFL_DEPTH_BANDS, NFL_DEPTH_FIXTURE, nflDepthBandStats } from './presets/nflPlayZones'
export type { NflThrow } from './presets/nflPlayZones'

// Text sizing helpers (label, value and halo sizes in CSS px).
export { unitsForPx, renderedPx, LABEL_PX, VALUE_PX, HALO_PX, DEFAULT_RENDER_WIDTH_PX, REFERENCE_RENDER_WIDTH_PX } from './core/text'

// Illustrative coverage shells (zones and man lines) for the coverage-aware pass-rush comparison.
export { buildCoverageShell, COVERAGE_SHELL_KEYS, COVERAGE_SHELL_LABELS, isShellKey } from './presets/coverageShellTemplates'
export type { CoverageShell, CoverageShellKey, CoverageShellOpts, ShellZone, ShellManLine } from './presets/coverageShellTemplates'

// Shared plot interaction (selection hook, tooltip overlay, placement, dense rule) and summary text.
export { usePlotSelection } from './interaction/usePlotSelection'
export type { PlotSelection, MarkProps, Rect } from './interaction/usePlotSelection'
export { PlotTooltip } from './interaction/PlotTooltip'
export { placeTooltip } from './interaction/placeTooltip'
export type { TooltipPlacement, TooltipSide } from './interaction/placeTooltip'
export { DENSE_MARK_THRESHOLD, isDense } from './interaction/denseRule'
export {
  summarizeRate,
  summarizeCount,
  summarizeDelta,
  illustrativeSummary,
  smallSampleLine,
  missingLine,
} from './plotSummary'
export type { RateSummary, CountSummary } from './plotSummary'
