// Marker primitive. Position is WORLD coordinates. `r` is in viewBox units
// (projected SVG user units), NOT world yards and NOT CSS pixels.
// Strokes use non-scaling-stroke (viz.css) so they stay in CSS pixels.
import type { MarkerShape, RenderLayer } from '../core/types'
import { useFieldProjection } from './useFieldProjection'

export type Tone = 'primary' | 'secondary' | 'muted' | 'alert'

export interface MarkerProps {
  /** World x; null renders nothing (never drawn at 0). */
  x: number | null
  /** World y; null renders nothing. */
  y: number | null
  /** Radius in viewBox units. */
  r: number
  shape: MarkerShape
  tone?: Tone
  label?: string
  /** Accessible description rendered as an SVG title (not drawn). */
  description?: string
  layer?: RenderLayer
}

/** Shape glyph shared by Marker and Legend, centered at (cx, cy) in viewBox units. */
export function MarkerShapeGlyph({ shape, cx, cy, r, tone = 'primary' }: {
  shape: MarkerShape; cx: number; cy: number; r: number; tone?: Tone
}) {
  const cls = `viz-marker-shape viz-tone-${tone}`
  if (shape === 'cross') {
    return (
      <g className={`${cls} viz-marker-cross`} data-shape="cross">
        <line className="viz-marker-halo" x1={cx - r} y1={cy - r} x2={cx + r} y2={cy + r} />
        <line className="viz-marker-halo" x1={cx - r} y1={cy + r} x2={cx + r} y2={cy - r} />
        <line x1={cx - r} y1={cy - r} x2={cx + r} y2={cy + r} />
        <line x1={cx - r} y1={cy + r} x2={cx + r} y2={cy - r} />
      </g>
    )
  }
  if (shape === 'dot') {
    return <circle className={`${cls} viz-marker-dot`} data-shape="dot" cx={cx} cy={cy} r={Math.max(1, r / 2)} />
  }
  return <circle className={`${cls} viz-marker-circle`} data-shape="circle" cx={cx} cy={cy} r={r} />
}

export function Marker({ x, y, r, shape, tone = 'primary', label, description }: MarkerProps) {
  const { project } = useFieldProjection()
  if (x === null || y === null || !Number.isFinite(x) || !Number.isFinite(y)) return null
  const { px, py } = project(x, y)
  return (
    <g className="viz-marker">
      {description ? <title>{description}</title> : null}
      <MarkerShapeGlyph shape={shape} cx={px} cy={py} r={r} tone={tone} />
      {label ? (
        <text className="viz-marker-label" x={px} y={py - r - 3}>
          {label}
        </text>
      ) : null}
    </g>
  )
}
Marker.vizLayer = 'marker'
