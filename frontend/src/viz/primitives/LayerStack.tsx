// LayerStack: groups children into <g data-layer> in fixed LAYER_ORDER
// regardless of declaration order. A child layer is its `layer` prop, else
// the component static `vizLayer`, else 'marker'.
import { Children, isValidElement, type ReactElement, type ReactNode } from 'react'
import { LAYER_ORDER, type RenderLayer } from '../core/types'
import { isDense } from '../interaction/denseRule'
import type { PlotSelection } from '../interaction/usePlotSelection'

const RENDER_LAYERS: readonly RenderLayer[] = LAYER_ORDER.filter((l): l is RenderLayer => l !== 'surface')

const DECORATIVE = new Set(['zone', 'density', 'path', 'vector', 'annotation', 'highlight'])

export interface LayerStackProps {
  children?: ReactNode
  /**
   * When given, each marker becomes its own focusable role="button" element
   * (pointer events on; Enter/Space also select). Its accessible name is the
   * marker's `label` prop. Pair with `<FootballField interactive>` so the root
   * is not role="img" (which would hide these buttons from assistive tech).
   */
  onSelect?: (event: React.MouseEvent<SVGGElement> | React.KeyboardEvent<SVGGElement>) => void
  /**
   * Shared selection. When given, marker layers become interactive through usePlotSelection
   * (aria-pressed, tooltip, Escape). Above the dense threshold no mark is a tab stop.
   */
  selection?: PlotSelection
  /** Stable selection key for a marker child; defaults to the child's React key or index. */
  keyOf?: (child: ReactNode, index: number) => string
}

function labelOf(child: ReactNode): string {
  if (!isValidElement(child)) return 'Marker'
  const label = (child as ReactElement<{ label?: unknown }>).props.label
  return typeof label === 'string' && label.trim() !== '' ? label : 'Marker'
}

/**
 * Resolve a child's render layer. An unknown layer (a typo, or 'surface', which
 * the field draws itself) is never dropped: it falls back to 'marker' and, in
 * dev, logs a warning.
 */
function layerOf(child: ReactNode): RenderLayer {
  if (!isValidElement(child)) return 'marker'
  const el = child as ReactElement<{ layer?: string }>
  const fromType = (el.type as { vizLayer?: string }).vizLayer
  const raw = el.props.layer ?? fromType ?? 'marker'
  if ((RENDER_LAYERS as readonly string[]).includes(raw)) return raw as RenderLayer
  if (import.meta.env.DEV) {
    console.warn(`LayerStack: unknown layer "${raw}"; rendering in the 'marker' layer. Valid layers: ${RENDER_LAYERS.join(', ')}`)
  }
  return 'marker'
}

export function LayerStack({ children, onSelect, selection, keyOf }: LayerStackProps) {
  const buckets = new Map<RenderLayer, ReactNode[]>()
  Children.toArray(children).forEach((child) => {
    const l = layerOf(child)
    const list = buckets.get(l) ?? []
    list.push(child)
    buckets.set(l, list)
  })
  return (
    <>
      {RENDER_LAYERS.filter((l) => buckets.has(l)).map((l) => {
        const interactive = l === 'marker' && (onSelect !== undefined || selection !== undefined)
        const dense = isDense(buckets.get(l)!.length)
        const decorative = DECORATIVE.has(l) || (l === 'marker' && !interactive)
        return (
          <g
            key={l}
            data-layer={l}
            className={decorative ? 'viz-decorative' : 'viz-interactive'}
          >
            {interactive
              ? buckets.get(l)!.map((child, i) => {
                  const reactKey = isValidElement(child) && child.key !== null ? child.key : i
                  if (selection) {
                    const markKey = keyOf ? keyOf(child, i) : String(reactKey)
                    return (
                      <g
                        key={reactKey}
                        className="viz-selectable"
                        {...selection.markProps(markKey, { label: labelOf(child), focusable: !dense })}
                      >
                        {child}
                      </g>
                    )
                  }
                  return (
                    <g
                      key={reactKey}
                      className="viz-selectable"
                      role="button"
                      tabIndex={0}
                      aria-label={labelOf(child)}
                      onClick={onSelect}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault()
                          // Held-key auto-repeat must not re-fire the selection (WR-06).
                          if (e.repeat) return
                          onSelect?.(e)
                        }
                      }}
                    >
                      {child}
                    </g>
                  )
                })
              : buckets.get(l)}
          </g>
        )
      })}
    </>
  )
}
