// Polygon primitive. Points are WORLD coordinates. Fill and stroke come from
// theme variables via viz.css; stroke is non-scaling.
import type { CSSProperties } from 'react'
import type { Point, RenderLayer } from '../core/types'
import type { Tone } from './Marker'
import { useFieldProjection } from './useFieldProjection'

export interface PolygonProps {
  points: Point[]
  tone?: Tone
  layer?: RenderLayer
  /** CSS color overriding the tone color. */
  fill?: string
  /** Opaque fill (fill-opacity 1). */
  solid?: boolean
  /** Dashed outline. */
  dashed?: boolean
  /** CSS color for the outline. */
  edge?: string
  /** Outline width in CSS px (inline strokeWidth; default from CSS). */
  edgeWidth?: number
}

export function Polygon({ points, tone = 'primary', fill, solid = false, dashed = false, edge, edgeWidth }: PolygonProps) {
  const { project } = useFieldProjection()
  if (points.length < 3 || points.some((p) => !Number.isFinite(p.x) || !Number.isFinite(p.y))) return null
  const pts = points.map((p) => { const q = project(p.x, p.y); return `${q.px},${q.py}` }).join(' ')
  const style: Record<string, string | number> = {}
  if (fill) style['--viz-tone'] = fill
  if (solid) style.fillOpacity = 1
  if (edge) style.stroke = edge
  if (edgeWidth !== undefined) style.strokeWidth = edgeWidth
  return (
    <polygon
      className={`viz-polygon viz-tone-${tone}${dashed ? ' viz-dashed' : ''}`}
      style={Object.keys(style).length ? (style as CSSProperties) : undefined}
      points={pts}
    />
  )
}
Polygon.vizLayer = 'zone'
