// Annotation primitive. x/y are WORLD coordinates; dx/dy are offsets in viewBox
// units (projected SVG user units), not yards or CSS pixels. Text is rendered
// as a React text node only (never HTML), and is non-interactive.
import type { RenderLayer } from '../core/types'
import { useFieldProjection } from './useFieldProjection'

export interface AnnotationProps {
  x: number | null
  y: number | null
  text: string
  dx?: number
  dy?: number
  layer?: RenderLayer
}

export function Annotation({ x, y, text, dx = 0, dy = 0 }: AnnotationProps) {
  const { project } = useFieldProjection()
  if (x === null || y === null || !Number.isFinite(x) || !Number.isFinite(y)) return null
  const { px, py } = project(x, y)
  return (
    <text className="viz-annotation" x={px + dx} y={py + dy}>
      {text}
    </text>
  )
}
Annotation.vizLayer = 'annotation'
