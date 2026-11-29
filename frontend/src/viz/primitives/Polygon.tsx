// Polygon primitive. Points are WORLD coordinates. Fill and stroke come from
// theme variables via viz.css; stroke is non-scaling.
import type { Point, RenderLayer } from '../core/types'
import type { Tone } from './Marker'
import { useFieldProjection } from './useFieldProjection'

export interface PolygonProps {
  points: Point[]
  tone?: Tone
  layer?: RenderLayer
}

export function Polygon({ points, tone = 'primary' }: PolygonProps) {
  const { project } = useFieldProjection()
  if (points.length < 3 || points.some((p) => !Number.isFinite(p.x) || !Number.isFinite(p.y))) return null
  const pts = points.map((p) => { const q = project(p.x, p.y); return `${q.px},${q.py}` }).join(' ')
  return <polygon className={`viz-polygon viz-tone-${tone}`} points={pts} />
}
Polygon.vizLayer = 'zone'
