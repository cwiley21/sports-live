// React binding of the scene registry (REG-01): layer type to renderer. Renderers are plain functions that
// return slot elements (no hooks); all rendering uses the existing plot components. Production types only:
// density is registered in pages/dev/devSceneRegistry.tsx so it never reaches the production bundle.
import { Fragment, type ReactElement, type ReactNode } from 'react'
import type { PlotSelection } from '../interaction/usePlotSelection'
import { Annotation } from '../primitives/Annotation'
import { SceneSpecError, type LayerSpec, type LegendLayerSpec, type SceneSpec } from '../core/sceneSpec'
import { HexHighlight, HexUnderlay } from './HexPlot'
import { ScatterPlot } from './ScatterPlot'
import { ZoneFills, ZoneLabels, type ZoneCell, type ZoneLabelUnits } from './ZonePlot'

export interface SceneRenderContext {
  highlightKey: string | null
  onHighlight?: (key: string | null) => void
  selectedKey?: string | null
  activeKey: string | null
  onSelect?: (key: string | null) => void
  onHover?: (key: string | null) => void
  labelUnits: ZoneLabelUnits
  /** Shared plot selection (never stored in specs or adapters). */
  selection?: PlotSelection
  labelOf?: (kind: 'zone' | 'hex' | 'point', key: string) => string
  /** Supplied by the caller so viz never imports components/. */
  renderLegend: (variant: LegendLayerSpec['variant'], nmax?: number) => ReactNode
}

export interface SceneSlots {
  underlay?: ReactNode
  content?: ReactNode
  external?: ReactNode
}

export type LayerRenderer<L extends { type: string } = LayerSpec> = (layer: L, ctx: SceneRenderContext, index: number) => SceneSlots
/** One renderer per layer type in the union, each receiving exactly its own layer shape. */
export type LayerRendererMap<L extends { type: string } = LayerSpec> = {
  readonly [T in L['type']]: LayerRenderer<Extract<L, { type: T }>>
}

export const PRODUCTION_RENDERERS: LayerRendererMap = {
  zone: (layer, ctx) => {
    const cells: ZoneCell[] = layer.cells.map((c) => ({ ...c, highlighted: ctx.highlightKey !== null && c.id === ctx.highlightKey }))
    return {
      underlay: <ZoneFills
          cells={cells}
          onHighlight={ctx.onHighlight}
          selection={ctx.selection}
          labelOf={ctx.labelOf ? (k) => ctx.labelOf!('zone', k) : undefined}
        />,
      content: <ZoneLabels cells={cells} labelUnits={ctx.labelUnits} />,
    }
  },
  points: (layer, ctx) => ({
    content: (
      <ScatterPlot
        primary={layer.primary}
        secondary={layer.secondary}
        selection={ctx.selection}
        labelOf={ctx.labelOf ? (k) => ctx.labelOf!('point', k) : undefined}
      />
    ),
  }),
  hex: (layer, ctx) => ({
    underlay: (
      <HexUnderlay
        bins={layer.bins}
        nmax={layer.nmax}
        minSample={layer.minSample}
        selectedKey={ctx.selectedKey}
        onSelect={ctx.onSelect}
        onHover={ctx.onHover}
        selection={ctx.selection}
        labelOf={ctx.labelOf ? (k) => ctx.labelOf!('hex', k) : undefined}
      />
    ),
    content: <HexHighlight bins={layer.bins} nmax={layer.nmax} activeKey={ctx.activeKey} />,
  }),
  annotation: (layer) => ({
    content: <Annotation x={layer.x} y={layer.y} text={layer.text} dx={layer.dx} dy={layer.dy} />,
  }),
  legend: (layer, ctx) => ({ external: ctx.renderLegend(layer.variant, layer.nmax) }),
}

/** Folds layers in declared order into slots. Fragments add no DOM. */
export function renderScene(spec: SceneSpec, ctx: SceneRenderContext): Required<SceneSlots>
export function renderScene<L extends { type: string }>(
  spec: { layers: readonly L[] },
  ctx: SceneRenderContext,
  renderers: LayerRendererMap<L>,
): Required<SceneSlots>
export function renderScene(spec: { layers: readonly { type: string }[] }, ctx: SceneRenderContext, renderers: object = PRODUCTION_RENDERERS): Required<SceneSlots> {
  const underlay: ReactElement[] = []
  const content: ReactElement[] = []
  const external: ReactElement[] = []
  spec.layers.forEach((layer, i) => {
    const t = (layer as { type: string }).type
    if (!Object.prototype.hasOwnProperty.call(renderers, t)) {
      throw new SceneSpecError(`layer ${i} (type ${JSON.stringify(t)}): field "type" has no renderer; allowed: ${Object.keys(renderers).join(', ')}`, {
        layerIndex: i,
        type: typeof t === 'string' ? t : null,
        field: 'type',
        allowed: Object.keys(renderers),
      })
    }
    // The one dynamic lookup: the type guard above proved `t` is an own key of the (typed) map.
    const slots = (renderers as Record<string, LayerRenderer<{ type: string }>>)[t](layer, ctx, i)
    if (slots.underlay) underlay.push(<Fragment key={i}>{slots.underlay}</Fragment>)
    if (slots.content) content.push(<Fragment key={i}>{slots.content}</Fragment>)
    if (slots.external) external.push(<Fragment key={i}>{slots.external}</Fragment>)
  })
  return { underlay: <>{underlay}</>, content: <>{content}</>, external: <>{external}</> }
}
