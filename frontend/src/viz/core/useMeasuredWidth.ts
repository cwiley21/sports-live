import { useEffect, useState, type RefObject } from 'react'
import { DEFAULT_RENDER_WIDTH_PX } from './text'

/**
 * Rendered CSS width of an element, kept current through ResizeObserver. Returns
 * DEFAULT_RENDER_WIDTH_PX before the first measure or when the element has no width.
 * The observer is disconnected on unmount; a missing ResizeObserver is tolerated.
 */
export function useMeasuredWidth(ref: RefObject<HTMLElement | null>): number {
  const [width, setWidth] = useState(DEFAULT_RENDER_WIDTH_PX)

  useEffect(() => {
    const el = ref.current
    if (!el) return undefined
    const measure = () => setWidth(el.clientWidth || DEFAULT_RENDER_WIDTH_PX)
    measure()
    if (typeof ResizeObserver === 'undefined') return undefined
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [ref])

  return width
}
