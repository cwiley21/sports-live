// Path primitive. Points are WORLD coordinates; null points break the line
// (never drawn through 0). Stroke is non-scaling (CSS pixels, see viz.css).
import type { Point, RenderLayer } from '../core/types'
import type { Tone } from './Marker'
import { useFieldProjection } from './useFieldProjection'

export interface PathProps {
  points: (Point | null)[]
  tone?: Tone
  dashed?: boolean
  layer?: RenderLayer
  /** Stroke width in CSS px (inline; default from CSS). */
  width?: number
}

export function Path({ points, tone = 'primary', dashed = false, width }: PathProps) {
  const { project } = useFieldProjection()
  const runs: string[] = []
  let cur: string[] = []
  const flush = () => {
    if (cur.length >= 2) runs.push(cur.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p}`).join(' '))
    cur = []
  }
  for (const p of points) {
    if (p === null || !Number.isFinite(p.x) || !Number.isFinite(p.y)) { flush(); continue }
    const { px, py } = project(p.x, p.y)
    cur.push(`${px} ${py}`)
  }
  flush()
  if (runs.length === 0) return null
  return (
    <g className={`viz-path viz-tone-${tone}`}>
      {runs.map((d, i) => (
        <path key={i} className={dashed ? 'viz-path-line viz-dashed' : 'viz-path-line'} d={d} style={width !== undefined ? { strokeWidth: width } : undefined} />
      ))}
    </g>
  )
}
Path.vizLayer = 'path'
