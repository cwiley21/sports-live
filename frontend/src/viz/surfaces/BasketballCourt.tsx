import { useId, useMemo, type CSSProperties, type ReactNode } from 'react'
import { createProjection, worldMatrix } from '../core/projection'
import { sanitizeId } from '../core/ids'
import { labelFontSize } from '../core/text'
import { FieldProjectionContext } from './FootballField'
import {
  COURT_BOUNDS, COURT_LINES, COURT_PADDING_FT, PAINT_RECT, courtViewBox,
} from './courtGeometry'
import '../viz.css'

/** Court dimensions are the verified NBA half-court measurements (observed, not estimated). */
export const COURT_PROVENANCE = 'observed'

export interface BasketballCourtProps {
  title: string
  description: string
  /** Label size in viewBox units (feet). Overrides the width-derived default. */
  labelSize?: number
  /** Purely decorative: hidden from assistive technology. */
  decorative?: boolean
  /**
   * Set when children are focusable marks. The svg is then neither aria-hidden nor role="img" (both would hide
   * or flatten the marks); the consumer's wrapper supplies the group name.
   */
  interactive?: boolean
  className?: string
  /** Drawn on the hardwood, under the court lines (e.g. zone fills). */
  underlay?: ReactNode
  /** Drawn above the court lines (markers, annotations, scatter). */
  children?: ReactNode
}

export function BasketballCourt({
  title, description, labelSize, decorative = false, interactive = false, className, underlay, children,
}: BasketballCourtProps) {
  const uid = sanitizeId(useId())
  const titleId = `${uid}-title`
  const descId = `${uid}-desc`

  const vb = courtViewBox()
  const projection = useMemo(
    () =>
      createProjection({
        bounds: COURT_BOUNDS,
        width: vb.width,
        height: vb.height,
        padding: COURT_PADDING_FT,
        flipY: true,
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [vb.width, vb.height],
  )
  const matrix = worldMatrix(projection)
  const svgStyle = { '--viz-label-size': `${labelSize ?? labelFontSize(vb.width)}px` } as CSSProperties

  // The padded wood fills the whole viewBox; the paint rect is the lane (world rect projected).
  const a = projection.project(PAINT_RECT.x, PAINT_RECT.y)
  const b = projection.project(PAINT_RECT.x + PAINT_RECT.width, PAINT_RECT.y + PAINT_RECT.height)
  const paint = {
    x: Math.min(a.px, b.px),
    y: Math.min(a.py, b.py),
    width: Math.abs(b.px - a.px),
    height: Math.abs(b.py - a.py),
  }

  const a11y = interactive
    ? ({ focusable: 'false' } as const)
    : decorative
    ? ({ 'aria-hidden': true, focusable: 'false' } as const)
    : ({ role: 'img', 'aria-labelledby': titleId, 'aria-describedby': descId } as const)

  return (
    <svg
      className={['viz-svg', 'viz-court', className].filter(Boolean).join(' ')}
      style={svgStyle}
      viewBox={projection.viewBox}
      preserveAspectRatio="xMidYMid meet"
      {...a11y}
    >
      {!decorative && !interactive && (
        <>
          <title id={titleId}>{title}</title>
          <desc id={descId}>{description}</desc>
        </>
      )}
      <g className="viz-surface" data-layer="surface">
        <rect className="viz-court-wood" x={0} y={0} width={vb.width} height={vb.height} />
        <rect className="viz-court-paint" x={paint.x} y={paint.y} width={paint.width} height={paint.height} />
      </g>
      <FieldProjectionContext.Provider value={projection}>
        <g data-layer="underlay">{underlay}</g>
        <g data-layer="lines" transform={matrix}>
          {COURT_LINES.map((l) => (
            <path
              key={l.id}
              data-line={l.id}
              className={l.dashed ? 'viz-court-line viz-court-line--dash' : 'viz-court-line'}
              d={l.d}
            />
          ))}
        </g>
        <g data-layer="content">{children}</g>
      </FieldProjectionContext.Provider>
    </svg>
  )
}
