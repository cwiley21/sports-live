import type { ReactElement } from 'react'
import { useFieldProjection } from '../primitives/useFieldProjection'
import type { Point } from '../core/types'
import { isDense } from '../interaction/denseRule'
import type { PlotSelection } from '../interaction/usePlotSelection'

export interface ScatterPlotProps {
  /** Filled circles, drawn on top. */
  primary: readonly Point[]
  /** Hollow crosses, drawn first (underneath). */
  secondary: readonly Point[]
  /** World units. */
  radius?: number
  ring?: number
  crossSize?: number
  /** Shared selection; when absent the plot renders exactly as before (no interactive marks). */
  selection?: PlotSelection
  /** Accessible text for a mark key (`p{i}` for primary point i). */
  labelOf?: (key: string) => string
  /** Accessible name of the group wrapper. */
  label?: string
  /** Id of a visible summary element. */
  describedBy?: string
}

// Half-size of the invisible hit circle in world units (about 44 CSS px at typical plot widths).
// Only the hit circle grows; the visible mark is unchanged.
const HIT_WORLD = 1.6

export function ScatterPlot({
  primary,
  secondary,
  radius = 0.6,
  ring = 0.15,
  crossSize = 1.1,
  selection,
  labelOf,
  label,
  describedBy,
}: ScatterPlotProps): ReactElement {
  const p = useFieldProjection()
  const r = radius * p.scale
  const half = (crossSize * p.scale) / 2
  // Secondary crosses are never interactive but still count toward density.
  const dense = isDense(primary.length + secondary.length)
  const groupProps = label ? { role: 'group' as const, 'aria-label': label, 'aria-describedby': describedBy } : {}
  const marks = primary.map((pt, i) => {
    const { px, py } = p.project(pt.x, pt.y)
    const key = `p${i}`
    const mark = selection ? selection.markProps(key, { label: labelOf?.(key) ?? `Mark ${key}`, focusable: !dense }) : null
    return { key, px, py, mark }
  })
  return (
    <g className="viz-scatter" {...groupProps}>
      {secondary.map((pt, i) => {
        const { px, py } = p.project(pt.x, pt.y)
        const lines = (cls: string) => (
          <>
            <line className={cls} x1={px - half} y1={py - half} x2={px + half} y2={py + half} />
            <line className={cls} x1={px - half} y1={py + half} x2={px + half} y2={py - half} />
          </>
        )
        return (
          <g key={`s${i}`} className="viz-scatter-cross">
            {lines('viz-scatter-cross-halo')}
            {lines('viz-scatter-cross-stroke')}
          </g>
        )
      })}
      {/* Two passes: every hit circle first, then every visible mark, so a neighbour's larger transparent hit
          area never paints over an earlier visible mark and steals its hover and click (WR-03). */}
      {marks.map(({ key, px, py, mark }) =>
        mark && !dense ? (
          <circle
            key={`h${key}`}
            className="viz-scatter-hit"
            data-mark-key={key}
            data-mark-hit="true"
            cx={px}
            cy={py}
            r={Math.max(r, HIT_WORLD * p.scale)}
            fill="transparent"
            aria-hidden="true"
            onClick={mark.onClick}
            onPointerEnter={mark.onPointerEnter}
            onPointerLeave={mark.onPointerLeave}
          />
        ) : null,
      )}
      {marks.map(({ key, px, py, mark }) => (
        <circle
          key={key}
          className="viz-scatter-filled"
          cx={px}
          cy={py}
          r={r}
          strokeWidth={ring * p.scale}
          {...(mark ?? {})}
        />
      ))}
    </g>
  )
}
