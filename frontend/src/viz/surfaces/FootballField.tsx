import { createContext, useId, useMemo, type ReactNode } from 'react'
import { createProjection, type Projection } from '../core/projection'
import { sanitizeId, svgUrlRef } from '../core/ids'
import {
  END_ZONE_YD, FIELD_LENGTH_YD, FIELD_WIDTH_YD, HASH_LEFT_X, HASH_RIGHT_X, HASH_TICK_LENGTH_YD,
  fieldBounds, yardLineLabel, yardLineYs, type FieldViewport,
} from './footballGeometry'
import { labelFontSize } from '../core/text'
import '../viz.css'

/** Provides the field projection to child primitives. */
export const FieldProjectionContext = createContext<Projection | null>(null)

const UNITS_PER_YD = 10
/** Yard-number distance from each sideline, in yards. */
const NUMBER_FROM_SIDELINE_YD = 12

export interface FootballFieldProps {
  title: string
  description: string
  viewport?: FieldViewport
  mirrorX?: boolean
  /**
   * 'portrait' (default) runs the field length bottom to top; 'landscape' rotates a quarter turn
   * clockwise in the projection (length runs left to right, end zones left and right). Text stays upright.
   */
  orientation?: 'portrait' | 'landscape'
  showNumbers?: boolean
  losY?: number
  /** Padding in viewBox units (default 10). */
  padding?: number
  /** Label size in viewBox units. Overrides the width-derived default (core/text.ts). */
  labelSize?: number
  /**
   * Set when children are interactive (LayerStack onSelect). The root then uses
   * role="group" instead of role={interactive ? 'group' : 'img'}, because role={interactive ? 'group' : 'img'} makes all
   * descendants presentational and would hide the focusable markers.
   */
  interactive?: boolean
  /** id of a visible summary element; when set, aria-describedby points at it instead of the internal desc. */
  summaryId?: string
  className?: string
  children?: ReactNode
}

export function FootballField({
  title, description, viewport = { kind: 'full' }, mirrorX = false, orientation = 'portrait', showNumbers = true,
  losY, padding = 10, labelSize, interactive = false, summaryId, className, children,
}: FootballFieldProps) {
  const uid = sanitizeId(useId())
  const clipId = `${uid}-clip`
  const titleId = `${uid}-title`
  const descId = `${uid}-desc`

  const bounds = fieldBounds(viewport)
  const landscape = orientation === 'landscape'
  const spanX = (bounds.xmax - bounds.xmin) * UNITS_PER_YD
  const spanY = (bounds.ymax - bounds.ymin) * UNITS_PER_YD
  const viewBoxWidth = (landscape ? spanY : spanX) + 2 * padding
  const viewBoxHeight = (landscape ? spanX : spanY) + 2 * padding
  const projection = useMemo(
    () =>
      createProjection({
        bounds,
        width: viewBoxWidth,
        height: viewBoxHeight,
        padding,
        mirrorX,
        orientation,
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [bounds.xmin, bounds.xmax, bounds.ymin, bounds.ymax, padding, mirrorX, orientation],
  )
  const { project } = projection
  // Label size is derived from the viewBox width so text stays >= 11 CSS px at 360 px (see core/text.ts).
  const svgStyle = { '--viz-label-size': `${labelSize ?? labelFontSize(viewBoxWidth)}px` } as React.CSSProperties
  const inView = (y: number) => y >= bounds.ymin && y <= bounds.ymax

  const rectOf = (x0: number, x1: number) => {
    const a = project(x0, bounds.ymax)
    const b = project(x1, bounds.ymin)
    return { rx: Math.min(a.px, b.px), ry: Math.min(a.py, b.py), rw: Math.abs(b.px - a.px), rh: Math.abs(b.py - a.py) }
  }
  // The field rectangle (full width) and the visible window (clip); they differ only with a lateral crop.
  const { rx, ry, rw, rh } = rectOf(0, FIELD_WIDTH_YD)
  const clip = rectOf(bounds.xmin, bounds.xmax)

  const edge = (edge: string, x1: number, y1: number, x2: number, y2: number) => {
    const a = project(x1, y1)
    const b = project(x2, y2)
    return { edge, x1: a.px, y1: a.py, x2: b.px, y2: b.py }
  }
  const sidelines = [
    edge('left', 0, bounds.ymin, 0, bounds.ymax),
    edge('right', FIELD_WIDTH_YD, bounds.ymin, FIELD_WIDTH_YD, bounds.ymax),
    ...(bounds.ymin === 0 ? [edge('back', 0, 0, FIELD_WIDTH_YD, 0)] : []),
    ...(bounds.ymax === FIELD_LENGTH_YD ? [edge('front', 0, FIELD_LENGTH_YD, FIELD_WIDTH_YD, FIELD_LENGTH_YD)] : []),
  ]

  const lines = yardLineYs().filter(inView)
  const hashYs: number[] = []
  for (let y = END_ZONE_YD; y <= FIELD_LENGTH_YD - END_ZONE_YD; y += 1) if (inView(y)) hashYs.push(y)

  const zones = [
    { y0: 0, y1: END_ZONE_YD },
    { y0: FIELD_LENGTH_YD - END_ZONE_YD, y1: FIELD_LENGTH_YD },
  ]
    .map((z) => ({ y0: Math.max(z.y0, bounds.ymin), y1: Math.min(z.y1, bounds.ymax) }))
    .filter((z) => z.y1 > z.y0)

  let los: ReactNode = null
  if (losY !== undefined && inView(losY)) {
    const a = project(0, losY)
    const b = project(FIELD_WIDTH_YD, losY)
    los = <line className="viz-los" x1={a.px} y1={a.py} x2={b.px} y2={b.py} />
  }

  return (
    <svg
      className={['viz-svg', 'viz-field', className].filter(Boolean).join(' ')}
      style={svgStyle}
      viewBox={projection.viewBox}
      preserveAspectRatio="xMidYMid meet"
      role={interactive ? 'group' : 'img'}
      aria-labelledby={titleId}
      aria-describedby={summaryId ?? descId}
    >
      <title id={titleId}>{title}</title>
      <desc id={descId}>{description}</desc>
      <defs>
        <clipPath id={clipId}>
          <rect x={clip.rx} y={clip.ry} width={clip.rw} height={clip.rh} />
        </clipPath>
      </defs>
      <g className="viz-surface" data-layer="surface" clipPath={svgUrlRef(clipId)}>
        <rect className="viz-field-bg" x={rx} y={ry} width={rw} height={rh} />
        {zones.map((z) => {
          const a = project(0, z.y1)
          const b = project(FIELD_WIDTH_YD, z.y0)
          return (
            <rect
              key={z.y0}
              className="viz-endzone"
              x={Math.min(a.px, b.px)}
              y={Math.min(a.py, b.py)}
              width={Math.abs(b.px - a.px)}
              height={Math.abs(b.py - a.py)}
            />
          )
        })}
        {lines.map((y) => {
          const a = project(0, y)
          const b = project(FIELD_WIDTH_YD, y)
          const goal = y === END_ZONE_YD || y === FIELD_LENGTH_YD - END_ZONE_YD
          return (
            <line
              key={y}
              className={goal ? 'viz-yard-line viz-goal-line' : 'viz-yard-line'}
              x1={a.px} y1={a.py} x2={b.px} y2={b.py}
            />
          )
        })}
        {hashYs.flatMap((y) =>
          [HASH_LEFT_X, HASH_RIGHT_X].map((x) => {
            const a = project(x - HASH_TICK_LENGTH_YD / 2, y)
            const b = project(x + HASH_TICK_LENGTH_YD / 2, y)
            return <line key={`${y}-${x}`} className="viz-hash" x1={a.px} y1={a.py} x2={b.px} y2={b.py} />
          }),
        )}
        {/* Boundary lines: the sidelines always; an end line only where the viewport reaches the real field end. */}
        {sidelines.map((l) => (
          <line key={l.edge} className="viz-sideline" data-edge={l.edge} x1={l.x1} y1={l.y1} x2={l.x2} y2={l.y2} />
        ))}
        {showNumbers &&
          lines.flatMap((y) => {
            const label = yardLineLabel(y)
            if (label === null) return []
            return [NUMBER_FROM_SIDELINE_YD, FIELD_WIDTH_YD - NUMBER_FROM_SIDELINE_YD].map((x) => {
              const p = project(x, y)
              return (
                <text key={`${y}-${x}`} className="viz-yard-number" x={p.px} y={p.py}>
                  {label}
                </text>
              )
            })
          })}
        {los}
      </g>
      <g data-layer="content" clipPath={svgUrlRef(clipId)}>
        <FieldProjectionContext.Provider value={projection}>{children}</FieldProjectionContext.Provider>
      </g>
    </svg>
  )
}
