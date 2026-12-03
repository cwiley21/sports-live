// Arrow primitive. from/to are WORLD coordinates. trimStart/trimEnd are in
// viewBox units (projected SVG user units), NOT world yards and NOT CSS pixels.
// Each instance owns a unique arrowhead <marker> id (sanitized useId).
import { useId, type CSSProperties } from 'react'
import { sanitizeId, svgUrlRef } from '../core/ids'
import type { Point, RenderLayer } from '../core/types'
import { trimSegment } from './arrowMath'
import type { Tone } from './Marker'
import { useFieldProjection } from './useFieldProjection'

export interface ArrowProps {
  /** World start; null or non-finite renders nothing (never drawn at 0). */
  from: Point | null
  /** World end; null or non-finite renders nothing. */
  to: Point | null
  /** viewBox units trimmed from the start. */
  trimStart?: number
  /** viewBox units trimmed from the end (leave room for the head). */
  trimEnd?: number
  tone?: Tone
  dashed?: boolean
  layer?: RenderLayer
  /** Stroke width in display units (non-scaling). Non-finite or non-positive values are ignored. */
  width?: number
  /** CSS color overriding the tone color for both the line and the arrowhead. */
  fill?: string
}

export function Arrow({ from, to, trimStart = 0, trimEnd = 0, tone = 'primary', dashed = false, width, fill }: ArrowProps) {
  const { project } = useFieldProjection()
  const headId = `${sanitizeId(useId())}-head`
  const finite = (p: Point | null): p is Point => p !== null && Number.isFinite(p.x) && Number.isFinite(p.y)
  if (!finite(from) || !finite(to)) return null
  const a = project(from.x, from.y)
  const b = project(to.x, to.y)
  const seg = trimSegment({ x: a.px, y: a.py }, { x: b.px, y: b.py }, trimStart, trimEnd)
  if (!seg) return null
  const strokeWidth = typeof width === 'number' && Number.isFinite(width) && width > 0 ? width : undefined
  const style = fill ? ({ '--viz-tone': fill } as CSSProperties) : undefined
  return (
    <g className={`viz-arrow viz-tone-${tone}`} style={style}>
      <defs>
        <marker id={headId} className="viz-arrowhead" viewBox="0 0 10 10" refX="9" refY="5"
          markerUnits="userSpaceOnUse" markerWidth="12" markerHeight="12" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" />
        </marker>
      </defs>
      <path
        className={dashed ? 'viz-arrow-line viz-dashed' : 'viz-arrow-line'}
        d={`M ${seg.a.x} ${seg.a.y} L ${seg.b.x} ${seg.b.y}`}
        strokeWidth={strokeWidth}
        markerEnd={svgUrlRef(headId)}
      />
    </g>
  )
}
Arrow.vizLayer = 'vector'
