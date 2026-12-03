import { useLayoutEffect, useRef, useState } from 'react'
import type { ReactElement } from 'react'
import { placeTooltip } from './placeTooltip'
import type { PlotSelection } from './usePlotSelection'

const FALLBACK_SIZE = { width: 240, height: 64 }

// HTML overlay for the active mark. The consumer's figure wrapper (the element that receives
// selection.rootProps) must be position: relative so the absolute left/top resolve against it.
// All content is rendered as React text children; never inject markup.
export function PlotTooltip({
  selection,
  title,
  lines,
}: {
  selection: PlotSelection
  title: string | null
  lines: string[]
}): ReactElement | null {
  const ref = useRef<HTMLDivElement>(null)
  const [size, setSize] = useState(FALLBACK_SIZE)
  const { activeKey, anchor, pinnedKey } = selection

  useLayoutEffect(() => {
    const el = ref.current
    if (!el || el.offsetWidth === 0) return
    setSize((cur) => (cur.width === el.offsetWidth && cur.height === el.offsetHeight ? cur : { width: el.offsetWidth, height: el.offsetHeight }))
  })

  if (activeKey === null || anchor === null) return null
  const pos = placeTooltip(anchor.markRect, anchor.figureRect, size)
  const cls = pinnedKey === activeKey ? 'viz-tooltip viz-tooltip--pinned' : 'viz-tooltip'

  return (
    <div ref={ref} className={cls} aria-hidden="true" style={{ position: 'absolute', left: pos.x, top: pos.y }}>
      {title !== null && <div className="viz-tooltip__title">{title}</div>}
      {lines.map((line, i) => (
        <div key={i} className="viz-tooltip__line">
          {line}
        </div>
      ))}
    </div>
  )
}
