import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { FocusEvent, KeyboardEvent, MouseEvent, PointerEvent, RefObject } from 'react'

export type Rect = { left: number; top: number; width: number; height: number }

export type MarkProps = {
  'data-mark-key': string
  onPointerEnter: (e: PointerEvent<Element>) => void
  onPointerLeave: () => void
  onFocus: (e: FocusEvent<Element>) => void
  onBlur: () => void
  onClick: (e: MouseEvent<Element>) => void
  role?: 'button'
  tabIndex?: 0
  'aria-pressed'?: boolean
  'aria-label'?: string
  onKeyDown?: (e: KeyboardEvent<Element>) => void
}

export type PlotSelection = {
  rootProps: { ref: RefObject<HTMLDivElement>; onKeyDown: (e: KeyboardEvent) => void }
  rootRef: RefObject<HTMLDivElement>
  pinnedKey: string | null
  previewKey: string | null
  activeKey: string | null
  anchor: { markRect: Rect; figureRect: Rect } | null
  markProps: (key: string, opts: { label: string; focusable: boolean }) => MarkProps
  toggle: (key: string) => void
  clear: () => void
  isPinned: (key: string) => boolean
}

const toRect = (r: DOMRect): Rect => ({ left: r.left, top: r.top, width: r.width, height: r.height })

function focusVisible(el: Element): boolean {
  try {
    return el.matches(':focus-visible')
  } catch {
    return true
  }
}

export function usePlotSelection(): PlotSelection {
  const rootRef = useRef<HTMLDivElement>(null)
  const [pinnedKey, setPinnedKey] = useState<string | null>(null)
  const [previewKey, setPreviewKey] = useState<string | null>(null)
  const [anchor, setAnchor] = useState<PlotSelection['anchor']>(null)

  const clear = useCallback(() => setPinnedKey(null), [])
  const toggle = useCallback((key: string) => setPinnedKey((cur) => (cur === key ? null : key)), [])
  const isPinned = useCallback((key: string) => pinnedKey === key, [pinnedKey])

  // Escape and outside taps clear a pin even when the mark no longer holds focus (iOS taps).
  useEffect(() => {
    if (pinnedKey === null) return undefined
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') clear()
    }
    const onDown = (e: Event) => {
      const root = rootRef.current
      if (root && e.target instanceof Node && root.contains(e.target)) return
      clear()
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('pointerdown', onDown)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('pointerdown', onDown)
    }
  }, [pinnedKey, clear])

  const activeKey = pinnedKey ?? previewKey

  const sameRect = (a: Rect, b: Rect) =>
    a.left === b.left && a.top === b.top && a.width === b.width && a.height === b.height

  // While a mark is active, a resize of the figure or the window forces a re-measure (WR-04). The bump
  // re-renders; the layout effect below then recomputes the anchor from the DOM.
  const [, setMeasureTick] = useState(0)
  useEffect(() => {
    const root = rootRef.current
    if (activeKey === null || !root) return undefined
    const bump = () => setMeasureTick((t) => t + 1)
    window.addEventListener('resize', bump)
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(bump)
    ro?.observe(root)
    return () => {
      window.removeEventListener('resize', bump)
      ro?.disconnect()
    }
  }, [activeKey])

  // Runs after every commit while a mark is active (no dependency list) so a pin whose mark has vanished
  // from the DOM (data refetch, bin change) is dropped instead of silently blocking every preview (WR-01).
  // setAnchor keeps the previous object when nothing moved, so this does not loop.
  useLayoutEffect(() => {
    const root = rootRef.current
    if (activeKey === null || !root) {
      setAnchor((cur) => (cur === null ? cur : null))
      return
    }
    // Compare attribute values by iteration; never build a selector from a data key.
    let found: Element | null = null
    for (const el of Array.from(root.querySelectorAll('[data-mark-key]'))) {
      if (el.getAttribute('data-mark-key') !== activeKey) continue
      // Prefer the visible mark over its invisible, larger hit target (Scatter) when both carry the key.
      if (!el.hasAttribute('data-mark-hit')) {
        found = el
        break
      }
      found ??= el
    }
    if (!found) {
      if (pinnedKey !== null && pinnedKey === activeKey) setPinnedKey(null)
      setAnchor((cur) => (cur === null ? cur : null))
      return
    }
    const next = { markRect: toRect(found.getBoundingClientRect()), figureRect: toRect(root.getBoundingClientRect()) }
    setAnchor((cur) =>
      cur && sameRect(cur.markRect, next.markRect) && sameRect(cur.figureRect, next.figureRect) ? cur : next,
    )
  })

  const markProps = useCallback(
    (key: string, opts: { label: string; focusable: boolean }): MarkProps => {
      const base: MarkProps = {
        'data-mark-key': key,
        onPointerEnter: (e) => {
          if (e.pointerType !== 'touch') setPreviewKey(key)
        },
        onPointerLeave: () => setPreviewKey((cur) => (cur === key ? null : cur)),
        onFocus: (e) => {
          if (focusVisible(e.currentTarget)) setPreviewKey(key)
        },
        onBlur: () => setPreviewKey((cur) => (cur === key ? null : cur)),
        onClick: () => toggle(key),
      }
      if (!opts.focusable) return base
      return {
        ...base,
        role: 'button',
        tabIndex: 0,
        'aria-pressed': pinnedKey === key,
        'aria-label': opts.label,
        onKeyDown: (e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            // Held-key auto-repeat must not re-toggle the pin (WR-06).
            if (e.repeat) return
            toggle(key)
          }
        },
      }
    },
    [pinnedKey, toggle],
  )

  const onKeyDown = useCallback(
    (e: KeyboardEvent) => {
      if (e.key === 'Escape') clear()
    },
    [clear],
  )

  return {
    rootProps: { ref: rootRef, onKeyDown },
    rootRef,
    pinnedKey,
    previewKey,
    activeKey,
    anchor,
    markProps,
    toggle,
    clear,
    isPinned,
  }
}
