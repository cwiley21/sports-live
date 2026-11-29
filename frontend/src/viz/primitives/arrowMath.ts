// Pure arrow geometry. All coordinates and trim lengths are in viewBox units
// (projected SVG user units), not world yards and not CSS pixels.
export interface XY { x: number; y: number }

/**
 * Shorten segment a->b by trimStart at a and trimEnd at b along its direction.
 * Returns null when the segment is not longer than the combined trim (or is degenerate).
 */
export function trimSegment(a: XY, b: XY, trimStart: number, trimEnd: number): { a: XY; b: XY } | null {
  const dx = b.x - a.x
  const dy = b.y - a.y
  const len = Math.hypot(dx, dy)
  const ts = Math.max(0, trimStart)
  const te = Math.max(0, trimEnd)
  if (!(len > 0) || len <= ts + te) return null
  const ux = dx / len
  const uy = dy / len
  return {
    a: { x: a.x + ux * ts, y: a.y + uy * ts },
    b: { x: b.x - ux * te, y: b.y - uy * te },
  }
}
