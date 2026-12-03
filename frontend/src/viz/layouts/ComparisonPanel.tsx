// Comparison layout: a fixed-scale schematic panel plus a metrics slot.
// The metrics slot never feeds geometry; both panels share one scale (312px wide).
import { Children, Fragment, isValidElement, useId, type ReactElement, type ReactNode } from 'react'
import { FootballField } from '../surfaces/FootballField'
import { fieldBounds, type FieldViewport } from '../surfaces/footballGeometry'
import { LayerStack } from '../primitives/LayerStack'
import { Marker, type Tone } from '../primitives/Marker'
import { Arrow } from '../primitives/Arrow'
import { Annotation } from '../primitives/Annotation'
import { Legend, type LegendEntry } from '../primitives/Legend'
import { useFieldProjection } from '../primitives/useFieldProjection'
import { validateScene } from '../core/validation'
import { sanitizeId } from '../core/ids'
import type { MarkersLayer, Scene, VectorsLayer } from '../core/types'

const UNITS_PER_YD = 10
const PANEL_WIDTH_PX = 312
const LABEL_PX = 11
/** Marker radius in viewBox units. Neighbouring markers sit >= 25 units apart, so the gap is 1.5x the diameter. */
export const PANEL_MARKER_R = 5
const MARKER_R = PANEL_MARKER_R
const EXTRA_GROUP = 'extra-rusher'

/** Label size in viewBox units that renders as 11 CSS px at the given rendered width. */
export function panelLabelSize(viewBoxWidth: number, renderedWidthPx: number = PANEL_WIDTH_PX): number {
  return Math.round(((LABEL_PX * viewBoxWidth) / renderedWidthPx) * 100) / 100
}

export function ComparisonLayout({ children }: { children?: ReactNode }) {
  return <div className="viz-comparison">{children}</div>
}

export interface ComparisonPanelProps {
  scene: Scene
  viewport: FieldViewport
  title: string
  caption?: string
  badge?: string
  metrics?: ReactNode
  legend?: LegendEntry[]
  losY?: number
  /** Heading level of the panel title. Default 3; use 4 when the panels sit under an h3. */
  titleLevel?: 3 | 4
  /** Extra field layers (Polygon, Path, Annotation) rendered in the layer stack before vectors and markers. */
  shell?: ReactNode
  /** Extra legend content rendered after the legend and before the caption. */
  legendExtra?: ReactNode
  /** id of a visible summary element rendered by the consumer; forwarded to the FootballField aria-describedby. */
  summaryId?: string
}

/** LayerStack classifies direct children only, so unwrap fragments to let each shell node find its layer. */
function flattenFragments(node: ReactNode): ReactNode[] {
  return Children.toArray(node).flatMap((c) =>
    isValidElement(c) && c.type === Fragment ? flattenFragments((c as ReactElement<{ children?: ReactNode }>).props.children) : [c],
  )
}

function DashedRing({ x, y, r }: { x: number; y: number; r: number }) {
  const { project } = useFieldProjection()
  const { px, py } = project(x, y)
  return <circle className="viz-ring viz-dashed viz-tone-primary" cx={px} cy={py} r={r} />
}

export function ComparisonPanel({ scene, viewport, title, caption, badge, metrics, legend, losY, titleLevel = 3, shell, legendExtra, summaryId }: ComparisonPanelProps) {
  const Title = titleLevel === 4 ? 'h4' : 'h3'
  const headingId = `${sanitizeId(useId())}-heading`
  const result = validateScene(scene)
  const excluded = new Set(result.exclusions.map((e) => `${e.layerId}/${e.itemId}`))
  const ok = (layerId: string, itemId: string) => !excluded.has(`${layerId}/${itemId}`)

  const bounds = fieldBounds(viewport)
  const viewBoxWidth = (bounds.xmax - bounds.xmin) * UNITS_PER_YD
  const effectiveLosY = losY ?? (viewport.kind === 'local' ? viewport.losY : undefined)

  const layers = result.errors.length === 0 ? scene.layers : []
  const markerLayers = layers.filter((l): l is MarkersLayer => l.type === 'markers')
  const vectorLayers = layers.filter((l): l is VectorsLayer => l.type === 'vectors')

  const toneOf = (shape: string, group?: string): Tone =>
    group === EXTRA_GROUP ? 'primary' : group === 'ball' ? 'alert' : shape === 'circle' ? 'secondary' : 'muted'

  return (
    <section className="viz-comparison-panel" aria-labelledby={headingId}>
      <Title id={headingId} className="viz-comparison-title">
        {title}
        {badge ? <> <span className="viz-badge">{badge}</span></> : null}
      </Title>
      <FootballField
        title={scene.title}
        description={scene.description}
        viewport={viewport}
        showNumbers={false}
        losY={effectiveLosY}
        padding={0}
        labelSize={panelLabelSize(viewBoxWidth)}
        className="viz-comparison-svg"
        summaryId={summaryId}
      >
        <LayerStack>
          {shell ? flattenFragments(shell) : null}
          {vectorLayers.flatMap((l) =>
            l.items.filter((i) => ok(l.id, i.id)).map((i) => (
              <Arrow
                key={`${l.id}-${i.id}`}
                from={i.from}
                to={i.to}
                trimEnd={6}
                tone={i.group === EXTRA_GROUP ? 'primary' : 'secondary'}
                dashed={i.dashed}
              />
            )),
          )}
          {markerLayers.flatMap((l) =>
            l.items.filter((i) => ok(l.id, i.id)).flatMap((i) => {
              const nodes = [
                <Marker
                  key={`${l.id}-${i.id}`}
                  x={i.at.x}
                  y={i.at.y}
                  r={MARKER_R}
                  shape={i.shape}
                  tone={toneOf(i.shape, i.group)}
                  label={i.label}
                />,
              ]
              if (i.group === EXTRA_GROUP) {
                nodes.push(<DashedRing key={`${l.id}-${i.id}-ring`} x={i.at.x} y={i.at.y} r={MARKER_R + 4} />)
                nodes.push(
                  <Annotation key={`${l.id}-${i.id}-note`} x={i.at.x} y={i.at.y} text="Extra rusher" dx={-70} dy={-30} />,
                )
              }
              return nodes
            }),
          )}
        </LayerStack>
      </FootballField>
      {badge ? <p className="viz-comparison-caption">Illustrative alignment</p> : null}
      {legend ? <Legend entries={legend} provenance={badge ? undefined : 'illustrative'} /> : null}
      {legendExtra}
      {caption ? <p className="viz-comparison-caption">{caption}</p> : null}
      {metrics ? <div className="viz-comparison-metrics">{metrics}</div> : null}
    </section>
  )
}
