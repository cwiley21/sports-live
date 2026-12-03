// Presentational hex renderer: neutral fill, size = shots. No fetching, no interaction state.
// The sign of a gap is never carried by hue. Hover is a supplement only; the required
// keyboard and touch path is the table rows next to the chart (Phase 25 rule). With a shared
// selection, hex paths are tab stops at 50 bins or fewer; above that they are not (the hidden
// table is the keyboard path) while hover, focus and tap feed the shared tooltip.
import { memo, useId, type ReactElement } from 'react'
import { useFieldProjection } from '../primitives/useFieldProjection'
import { sanitizeId } from '../core/ids'
import { COURT_BOUNDS } from '../surfaces/courtGeometry'
import { isDense } from '../interaction/denseRule'
import type { PlotSelection } from '../interaction/usePlotSelection'
import { hexRadiusFor, hexVertices, type HexBin } from './hexbin'

export interface HexUnderlayProps {
  bins: readonly HexBin[]
  /** Shared max shots; panels being compared must pass the same value. */
  nmax: number
  /** Bins with fewer shots get a dashed outline. They are never hidden. */
  minSample: number
  onSelect?: (key: string | null) => void
  onHover?: (key: string | null) => void
  selectedKey?: string | null
  selection?: PlotSelection
  labelOf?: (key: string) => string
}

export interface HexHighlightProps {
  bins: readonly HexBin[]
  nmax: number
  activeKey: string | null
}

type Project = (x: number, y: number) => { px: number; py: number }

/** Path data from numeric coordinates only; null when any vertex is non-finite. */
function hexPath(bin: HexBin, nmax: number, project: Project): string | null {
  if (!(bin.fga >= 1) || !Number.isFinite(bin.center.x) || !Number.isFinite(bin.center.y)) return null
  const verts = hexVertices(bin.center, hexRadiusFor(bin.fga, nmax)).map((v) => project(v.x, v.y))
  if (verts.some((v) => !Number.isFinite(v.px) || !Number.isFinite(v.py))) return null
  return `M${verts.map((v) => `${v.px.toFixed(3)},${v.py.toFixed(3)}`).join('L')}Z`
}

// Memoized: hover and focus change the readout, not the bins, so the hex paths are not rebuilt on every hover (IN-01).
// Callers must pass stable bins and callbacks for this to hold.
export const HexUnderlay = memo(function HexUnderlay({
  bins,
  nmax,
  minSample,
  onSelect,
  onHover,
  selectedKey = null,
  selection,
  labelOf,
}: HexUnderlayProps): ReactElement {
  const p = useFieldProjection()
  const clipId = `${sanitizeId(useId())}-hex-clip`
  const a = p.project(COURT_BOUNDS.xmin, COURT_BOUNDS.ymin)
  const b = p.project(COURT_BOUNDS.xmax, COURT_BOUNDS.ymax)
  const x = Math.min(a.px, b.px)
  const y = Math.min(a.py, b.py)
  const focusable = !isDense(bins.length)
  return (
    <g className="viz-hex-layer">
      <clipPath id={clipId}>
        <rect x={x} y={y} width={Math.abs(b.px - a.px)} height={Math.abs(b.py - a.py)} />
      </clipPath>
      <g clipPath={`url(#${clipId})`}>
        {bins.map((bin) => {
          const d = hexPath(bin, nmax, p.project)
          if (d === null) return null
          const small = bin.fga < minSample
          const mark = selection
            ? selection.markProps(bin.key, { label: labelOf?.(bin.key) ?? `Bin ${bin.key}`, focusable })
            : null
          return (
            <path
              {...(mark ?? {})}
              key={bin.key}
              d={d}
              data-key={bin.key}
              className={
                'viz-hex' + (small ? ' viz-hex--small' : '') + (selectedKey === bin.key ? ' viz-hex--active' : '')
              }
              onClick={
                onSelect || mark
                  ? (e) => {
                      mark?.onClick(e)
                      onSelect?.(selectedKey === bin.key ? null : bin.key)
                    }
                  : undefined
              }
              onMouseEnter={onHover ? () => onHover(bin.key) : undefined}
              onMouseLeave={onHover ? () => onHover(null) : undefined}
            />
          )
        })}
      </g>
    </g>
  )
})

export function HexHighlight({ bins, nmax, activeKey }: HexHighlightProps): ReactElement | null {
  const p = useFieldProjection()
  if (activeKey === null) return null
  const bin = bins.find((h) => h.key === activeKey)
  if (!bin) return null
  const d = hexPath(bin, nmax, p.project)
  if (d === null) return null
  return (
    <g className="viz-hex-highlight">
      <path d={d} data-key={bin.key} className="viz-hex-outline" />
    </g>
  )
}
