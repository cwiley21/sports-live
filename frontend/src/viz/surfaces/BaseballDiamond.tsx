import { useId, useMemo, type CSSProperties, type ReactNode } from 'react'
import { createProjection, worldMatrix } from '../core/projection'
import { sanitizeId, svgUrlRef } from '../core/ids'
import { LABEL_PX, REFERENCE_RENDER_WIDTH_PX, unitsForPx } from '../core/text'
import { FieldProjectionContext } from './FootballField'
import {
  BASES, BASE_PATH_WIDTH_FT, DIAMOND_BOUNDS, DIAMOND_PROVENANCE, DIAMOND_VIEWBOX, HOME,
  HOME_DIRT_CIRCLE, INFIELD_DIRT_CIRCLE, MOUND, basePathSegments, baseSquareCorners,
  foulLines, foulWedgePolygon, grassInfieldPolygon, homePlateCorners,
} from './diamondGeometry'
import '../viz.css'

export const DIAMOND_TITLE = 'Baseball diamond. Illustrative fixture.'
export const DIAMOND_DESC =
  'Bases 90 feet apart, home plate at the bottom, center field at the top. No park-specific outfield.'
export const DIAMOND_NOTE = 'Illustrative diamond. Bases 90 ft apart. No park-specific outfield.'
export { DIAMOND_PROVENANCE }

export interface BaseballDiamondProps {
  title?: string
  description?: string
  /** Label size in viewBox units. Default renders at 11 CSS px when the frame is 312px wide. */
  labelSize?: number
  className?: string
  children?: ReactNode
}

type Pt = { x: number; y: number }
const pts = (ps: Pt[]) => ps.map((p) => `${p.x},${p.y}`).join(' ')

export function BaseballDiamond({ title = DIAMOND_TITLE, description = DIAMOND_DESC, labelSize, className, children }: BaseballDiamondProps) {
  const uid = sanitizeId(useId())
  const titleId = `${uid}-title`
  const descId = `${uid}-desc`
  const wedgeId = `${uid}-wedge`
  const { width, height } = DIAMOND_VIEWBOX

  const projection = useMemo(
    () => createProjection({ bounds: DIAMOND_BOUNDS, width, height, padding: 0 }),
    [width, height],
  )
  const matrix = worldMatrix(projection)
  const size = labelSize ?? unitsForPx(LABEL_PX, width, REFERENCE_RENDER_WIDTH_PX)
  const svgStyle = { '--viz-label-size': `${size}px` } as CSSProperties

  const labels = [
    { text: '1B', at: projection.project(BASES.first.x + 10, BASES.first.y) },
    { text: '2B', at: projection.project(BASES.second.x, BASES.second.y + 8) },
    { text: '3B', at: projection.project(BASES.third.x - 10, BASES.third.y) },
    { text: 'HOME', at: projection.project(HOME.x, -9) },
  ]

  return (
    <div className="viz-baseball-frame">
      <span className="viz-badge">Illustrative</span>
      <svg
        className={['viz-svg', 'viz-diamond', className].filter(Boolean).join(' ')}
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
          <rect className="viz-diamond-grass" x={0} y={0} width={width} height={height} />
          <g transform={matrix}>
            <defs>
              <clipPath id={wedgeId}>
                <polygon points={pts(foulWedgePolygon())} />
              </clipPath>
            </defs>
            <circle
              className="viz-diamond-dirt"
              cx={INFIELD_DIRT_CIRCLE.cx}
              cy={INFIELD_DIRT_CIRCLE.cy}
              r={INFIELD_DIRT_CIRCLE.r}
              clipPath={svgUrlRef(wedgeId)}
            />
            <polygon className="viz-diamond-grass" points={pts(grassInfieldPolygon())} />
            {basePathSegments().map((s, i) => (
              <line
                key={i}
                className="viz-diamond-dirt viz-diamond-path"
                x1={s.x1} y1={s.y1} x2={s.x2} y2={s.y2}
                strokeWidth={BASE_PATH_WIDTH_FT}
              />
            ))}
            <circle className="viz-diamond-dirt" cx={HOME_DIRT_CIRCLE.cx} cy={HOME_DIRT_CIRCLE.cy} r={HOME_DIRT_CIRCLE.r} />
            <circle className="viz-diamond-dirt" cx={MOUND.x} cy={MOUND.y} r={MOUND.dirtRadius} />
            {[BASES.first, BASES.second, BASES.third].map((b, i) => (
              <polygon key={i} className="viz-diamond-base" points={pts(baseSquareCorners(b))} />
            ))}
            <polygon className="viz-diamond-base" points={pts(homePlateCorners())} />
            {foulLines().map((l, i) => (
              <line key={i} className="viz-diamond-foul" x1={l.x1} y1={l.y1} x2={l.x2} y2={l.y2} />
            ))}
          </g>
          {labels.map((l) => (
            <text key={l.text} className="viz-diamond-label" x={l.at.px} y={l.at.py} dy="0.35em">{l.text}</text>
          ))}
        </g>
        <FieldProjectionContext.Provider value={projection}>
          <g data-layer="content">{children}</g>
        </FieldProjectionContext.Provider>
      </svg>
      <p className="viz-baseball-note">{DIAMOND_NOTE}</p>
    </div>
  )
}
