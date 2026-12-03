// Scatter point validation. Invalid or out-of-range points are dropped, never moved.
import type { Bounds } from '../core/types'

export function prepareScatter<T extends { x: number; y: number }>(
  items: readonly T[],
  bounds: Bounds,
): { kept: T[]; dropped: number } {
  const kept: T[] = []
  let dropped = 0
  for (const it of items) {
    const ok =
      Number.isFinite(it.x) && Number.isFinite(it.y) &&
      it.x >= bounds.xmin && it.x <= bounds.xmax &&
      it.y >= bounds.ymin && it.y <= bounds.ymax
    if (ok) kept.push(it)
    else dropped += 1
  }
  return { kept, dropped }
}
