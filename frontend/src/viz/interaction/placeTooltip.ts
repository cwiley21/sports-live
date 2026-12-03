import type { Rect } from './usePlotSelection'

export type TooltipSide = 'above' | 'below' | 'left' | 'right'
export type TooltipPlacement = { side: TooltipSide; x: number; y: number }

// Gap between mark and tooltip: the --space-sm token (8px).
const GAP = 8

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(v, Math.max(lo, hi)))

const intersects = (a: Rect, b: Rect) =>
  a.left < b.left + b.width && a.left + a.width > b.left && a.top < b.top + b.height && a.top + a.height > b.top

// Pure placement: no DOM access. Coordinates in and out are figure-relative pixels after the
// mark rect is shifted by the figure origin. Order: above, below, right, left. If nothing fits
// inside the figure, use the side with the most free space and let it overflow along the main
// axis so the tooltip never covers the mark.
export function placeTooltip(
  markRect: Rect,
  figureRect: Rect,
  size: { width: number; height: number },
): TooltipPlacement {
  const m: Rect = {
    left: markRect.left - figureRect.left,
    top: markRect.top - figureRect.top,
    width: markRect.width,
    height: markRect.height,
  }
  const fw = figureRect.width
  const fh = figureRect.height
  const cx = m.left + m.width / 2
  const cy = m.top + m.height / 2
  const xCentered = clamp(cx - size.width / 2, 0, fw - size.width)
  const yCentered = clamp(cy - size.height / 2, 0, fh - size.height)

  const rectAt = (x: number, y: number): Rect => ({ left: x, top: y, width: size.width, height: size.height })
  const fits = (r: Rect) => r.left >= 0 && r.top >= 0 && r.left + r.width <= fw && r.top + r.height <= fh && !intersects(r, m)

  const candidates: TooltipPlacement[] = [
    { side: 'above', x: xCentered, y: m.top - size.height - GAP },
    { side: 'below', x: xCentered, y: m.top + m.height + GAP },
    { side: 'right', x: m.left + m.width + GAP, y: yCentered },
    { side: 'left', x: m.left - size.width - GAP, y: yCentered },
  ]
  for (const c of candidates) {
    if (fits(rectAt(c.x, c.y))) return c
  }

  const space: Record<TooltipSide, number> = {
    above: m.top,
    below: fh - (m.top + m.height),
    left: m.left,
    right: fw - (m.left + m.width),
  }
  const side = (Object.keys(space) as TooltipSide[]).reduce((best, s) => (space[s] > space[best] ? s : best), 'above')
  return candidates.find((c) => c.side === side) ?? candidates[0]
}
