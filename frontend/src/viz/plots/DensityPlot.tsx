// Dev-only density renderer (ADV-02). Must not be exported from viz/index.ts or imported by production code.
import { useId, useMemo, type ReactElement } from 'react'
import { useFieldProjection } from '../primitives/useFieldProjection'
import { worldMatrix } from '../core/projection'
import { sanitizeId } from '../core/ids'
import { COURT_BOUNDS } from '../surfaces/courtGeometry'
import { computeDensity, type DensityPoint } from './density'

export interface DensityPlotProps {
  points: readonly DensityPoint[]
  weights?: readonly number[]
  mode?: 'absolute' | 'normalized'
  /** Shared peak (shots per sq ft) for absolute mode across comparison panels. */
  peak?: number
  /** Band index (0 = lightest) to emphasize, or null. Driven by legend swatch focus or tap; no pointer handlers here. */
  highlightBand?: number | null
  /** Accessible name of the figure. Bands are not marks: no tooltip, no tab stops. */
  label?: string
  /** Id of a visible summary element. */
  describedBy?: string
}

export function DensityPlot({ points, weights, mode = 'normalized', peak, highlightBand = null, label, describedBy }: DensityPlotProps): ReactElement {
  const p = useFieldProjection()
  const clipId = `${sanitizeId(useId())}-density-clip`
  // Keyed on data identity and config only: re-renders and highlight changes never recompute.
  const result = useMemo(() => computeDensity(points, { weights, mode, peak }), [points, weights, mode, peak])
  const matrix = worldMatrix(p)
  const groupProps = label ? { role: 'group' as const, 'aria-label': label, 'aria-describedby': describedBy } : {}

  if (result.bands.length === 0) {
    const c = p.project(0, 20)
    // The only text this component draws.
    return (
      <text className="viz-density-empty" x={c.px} y={c.py} textAnchor="middle">
        No shots to plot.
      </text>
    )
  }
  const { xmin, xmax, ymin, ymax } = COURT_BOUNDS
  return (
    <g className="viz-density" transform={matrix} {...groupProps}>
      <clipPath id={clipId}>
        <rect x={xmin} y={ymin} width={xmax - xmin} height={ymax - ymin} />
      </clipPath>
      <g clipPath={`url(#${clipId})`}>
        {result.bands.map((b, i) => (
          <path
            key={b.threshold}
            data-band={i}
            d={b.path}
            fillRule="evenodd"
            className={
              `viz-density-band viz-density-band--${i + 1}` + (highlightBand === i ? ' viz-density-band--active' : '')
            }
          />
        ))}
      </g>
    </g>
  )
}
