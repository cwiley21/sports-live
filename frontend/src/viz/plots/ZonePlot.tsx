import type { ReactElement } from 'react'
import { useFieldProjection } from '../primitives/useFieldProjection'
import { worldMatrix } from '../core/projection'
import { isDense } from '../interaction/denseRule'
import type { PlotSelection } from '../interaction/usePlotSelection'

export type ZoneLineKind = 'name' | 'value' | 'delta' | 'sample'

export interface ZoneLabelSpec {
  x: number
  y: number
  anchor: 'start' | 'middle' | 'end'
  lines: { kind: ZoneLineKind; text: string; italic?: boolean }[]
  leader?: { x1: number; y1: number; x2: number; y2: number }
}

export interface ZoneCell {
  id: string
  /** Path data in WORLD coordinates. */
  d: string
  evenOdd?: boolean
  tone: 'above' | 'below'
  opacity: number
  highlighted?: boolean
  label?: ZoneLabelSpec
}

/** Label sizes in viewBox units (callers compute them with unitsForPx). */
export interface ZoneLabelUnits {
  name: number
  value: number
  halo: number
}

export interface ZoneFillsProps {
  cells: readonly ZoneCell[]
  onHighlight?: (id: string | null) => void
  /** Shared selection; when absent only the legacy onHighlight hover path exists. */
  selection?: PlotSelection
  labelOf?: (key: string) => string
}

export interface ZoneLabelsProps {
  cells: readonly ZoneCell[]
  labelUnits: ZoneLabelUnits
  lineHeight?: number
}

export function ZoneFills({ cells, onHighlight, selection, labelOf }: ZoneFillsProps): ReactElement {
  const p = useFieldProjection()
  // The highlighted cell is drawn last so its outline is never covered.
  const ordered = [...cells.filter((c) => !c.highlighted), ...cells.filter((c) => c.highlighted)]
  const focusable = !isDense(cells.length)
  return (
    <g className="viz-zone-fills" transform={worldMatrix(p)}>
      {ordered.map((c) => (
        <path
          {...(selection ? selection.markProps(c.id, { label: labelOf?.(c.id) ?? `Zone ${c.id}`, focusable }) : {})}
          key={c.id}
          d={c.d}
          data-zone={c.id}
          className={`viz-zone viz-zone--${c.tone === 'above' ? 'above' : 'below'}${c.highlighted ? ' is-highlighted' : ''}`}
          fillRule={c.evenOdd ? 'evenodd' : undefined}
          style={{ fillOpacity: c.opacity }}
          onMouseEnter={onHighlight ? () => onHighlight(c.id) : undefined}
          onMouseLeave={onHighlight ? () => onHighlight(null) : undefined}
        />
      ))}
    </g>
  )
}

export function ZoneLabels({ cells, labelUnits, lineHeight = 1.25 }: ZoneLabelsProps): ReactElement {
  const p = useFieldProjection()
  const ordered = [...cells.filter((c) => !c.highlighted), ...cells.filter((c) => c.highlighted)]
  return (
    <g className="viz-zone-labels">
      {ordered.map((c) => {
        const l = c.label
        if (!l || l.lines.length === 0) return null
        const { px, py } = p.project(l.x, l.y)
        const sizes = l.lines.map((ln) => (ln.kind === 'value' ? labelUnits.value : labelUnits.name))
        const heights = sizes.map((s) => s * lineHeight)
        const total = heights.reduce((a, b) => a + b, 0)
        let cursor = py - total / 2
        const leader = l.leader
        const a = leader ? p.project(leader.x1, leader.y1) : null
        const b = leader ? p.project(leader.x2, leader.y2) : null
        return (
          <g key={c.id} className="viz-zone-label" data-zone={c.id}>
            {a && b && (
              <>
                <line className="viz-zone-leader" x1={a.px} y1={a.py} x2={b.px} y2={b.py} />
                <circle className="viz-zone-leader-dot" cx={b.px} cy={b.py} r={0.3 * p.scale} />
              </>
            )}
            {l.lines.map((ln, i) => {
              const y = cursor + heights[i] / 2
              cursor += heights[i]
              return (
                <text
                  key={i}
                  className={`viz-zone-text viz-zone-text--${ln.kind}${ln.italic ? ' is-italic' : ''}`}
                  x={px}
                  y={y}
                  textAnchor={l.anchor}
                  dominantBaseline="central"
                  fontSize={sizes[i]}
                  strokeWidth={labelUnits.halo}
                >
                  {ln.text}
                </text>
              )
            })}
          </g>
        )
      })}
    </g>
  )
}

export interface ZonePlotProps extends ZoneFillsProps, ZoneLabelsProps {}

export function ZonePlot({ cells, onHighlight, selection, labelOf, labelUnits, lineHeight }: ZonePlotProps): ReactElement {
  return (
    <>
      <ZoneFills cells={cells} onHighlight={onHighlight} selection={selection} labelOf={labelOf} />
      <ZoneLabels cells={cells} labelUnits={labelUnits} lineHeight={lineHeight} />
    </>
  )
}
