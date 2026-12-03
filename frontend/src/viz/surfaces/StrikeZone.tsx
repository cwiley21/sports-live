import { useId, useMemo, type CSSProperties, type ReactNode } from 'react'
import { createProjection, worldMatrix } from '../core/projection'
import { sanitizeId } from '../core/ids'
import { LABEL_PX, REFERENCE_RENDER_WIDTH_PX, unitsForPx } from '../core/text'
import { FieldProjectionContext } from './FootballField'
import {
  STRIKEZONE_BOUNDS, STRIKEZONE_VIEWBOX, STRIKEZONE_PROVENANCE, ZONE_BOX,
  platePolygon, zoneGridLines,
} from './strikeZoneGeometry'
import '../viz.css'

export const STRIKEZONE_TITLE = "Strike zone, catcher's view. Illustrative fixture."
export const STRIKEZONE_DESC = 'Zone 17 inches wide, 1.5 to 3.5 feet above ground. Home plate below.'
export const STRIKEZONE_NOTE = "Illustrative zone: 1.5 to 3.5 ft above ground. Plate 17 in wide. Catcher's view."
export { STRIKEZONE_PROVENANCE }

export interface StrikeZoneProps {
  title?: string
  description?: string
  /** Label size in viewBox units. Default renders at 11 CSS px when the frame is 312px wide. */
  labelSize?: number
  className?: string
  children?: ReactNode
}

export function StrikeZone({ title = STRIKEZONE_TITLE, description = STRIKEZONE_DESC, labelSize, className, children }: StrikeZoneProps) {
  const uid = sanitizeId(useId())
  const titleId = `${uid}-title`
  const descId = `${uid}-desc`
  const { width, height } = STRIKEZONE_VIEWBOX

  const projection = useMemo(
    () => createProjection({ bounds: STRIKEZONE_BOUNDS, width, height, padding: 0 }),
    [width, height],
  )
  const matrix = worldMatrix(projection)
  const size = labelSize ?? unitsForPx(LABEL_PX, width, REFERENCE_RENDER_WIDTH_PX)
  const svgStyle = { '--viz-label-size': `${size}px` } as CSSProperties
  const plate = platePolygon().map(([x, z]) => `${x},${z}`).join(' ')
  const label = projection.project(1.2, -0.25)

  return (
    <div className="viz-strikezone-frame">
      <span className="viz-badge">Illustrative</span>
      <svg
        className={['viz-svg', 'viz-strikezone', className].filter(Boolean).join(' ')}
        style={svgStyle}
        viewBox={projection.viewBox}
        preserveAspectRatio="xMidYMid meet"
        role="img"
        aria-labelledby={titleId}
        aria-describedby={descId}
      >
        <title id={titleId}>{title}</title>
        <desc id={descId}>{description}</desc>
        <g className="viz-surface" data-layer="surface">
          <rect className="viz-sz-backdrop" x={0} y={0} width={width} height={height} />
          <g transform={matrix}>
            <rect
              className="viz-sz-zone"
              x={ZONE_BOX.xmin}
              y={ZONE_BOX.zmin}
              width={ZONE_BOX.xmax - ZONE_BOX.xmin}
              height={ZONE_BOX.zmax - ZONE_BOX.zmin}
            />
            {zoneGridLines().map((l, i) => (
              <line key={i} className="viz-sz-grid" x1={l.x1} y1={l.y1} x2={l.x2} y2={l.y2} />
            ))}
            <polygon className="viz-sz-plate" points={plate} />
          </g>
          <text className="viz-sz-label" x={label.px} y={label.py} dy="0.35em">17 in</text>
        </g>
        <FieldProjectionContext.Provider value={projection}>
          <g data-layer="content">{children}</g>
        </FieldProjectionContext.Provider>
      </svg>
      <p className="viz-baseball-note">{STRIKEZONE_NOTE}</p>
    </div>
  )
}
