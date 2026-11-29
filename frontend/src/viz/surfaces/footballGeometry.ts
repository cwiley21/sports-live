// Regulation football field geometry. Canonical yards: x across (0..53.333), y along (0..120).
// End zones occupy y 0-10 and 110-120; goal lines at y=10 and y=110.
import type { Bounds } from '../core/types'

/** NFL rulebook Rule 1: field is 160 ft (53 1/3 yd) wide. */
export const FIELD_WIDTH_YD = 160 / 3
/** Rule 1: 100 yd playing field plus two 10 yd end zones. */
export const FIELD_LENGTH_YD = 120
/** Rule 1: each end zone is 10 yd deep. */
export const END_ZONE_YD = 10
/** NFL hash marks: 70 ft 9 in (849 in = 23.5833 yd) from each sideline. */
export const HASH_FROM_SIDELINE_YD = 70.75 / 3
/** Left hash x position (yd from the left sideline). */
export const HASH_LEFT_X = HASH_FROM_SIDELINE_YD
/** Right hash x position; mirror of the left. Gap between hashes is 18 ft 6 in (6.1667 yd). */
export const HASH_RIGHT_X = FIELD_WIDTH_YD - HASH_FROM_SIDELINE_YD
/** Hash tick length: 2 ft (2/3 yd), per rulebook inbounds line marking. */
export const HASH_TICK_LENGTH_YD = 2 / 3
/** Major yard lines every 5 yd. */
export const YARD_LINE_STEP_YD = 5

export type FieldViewport =
  | { kind: 'full' }
  | {
      kind: 'local'
      losY: number
      aheadYd: number
      behindYd: number
      /** Optional lateral crop: show only +/- lateralYd around the field center (x = 26.67). Omitted = full width. */
      lateralYd?: number
    }

/** y of every 5-yd line from goal line to goal line (21 lines). */
export function yardLineYs(): number[] {
  const out: number[] = []
  for (let y = END_ZONE_YD; y <= FIELD_LENGTH_YD - END_ZONE_YD; y += YARD_LINE_STEP_YD) out.push(y)
  return out
}

/** Number label for a line (10,20,30,40,50,40,...), or null for goal lines and 5-yd lines. */
export function yardLineLabel(y: number): number | null {
  const yd = y - END_ZONE_YD
  if (yd <= 0 || yd >= 100 || yd % 10 !== 0) return null
  return yd <= 50 ? yd : 100 - yd
}

/** Bounds for a viewport. A local window outside the field throws (never silently clamped). */
export function fieldBounds(viewport: FieldViewport): Bounds {
  if (viewport.kind === 'full') return { xmin: 0, xmax: FIELD_WIDTH_YD, ymin: 0, ymax: FIELD_LENGTH_YD }
  const { losY, aheadYd, behindYd, lateralYd } = viewport
  if (lateralYd !== undefined && (!Number.isFinite(lateralYd) || lateralYd <= 0 || lateralYd > FIELD_WIDTH_YD / 2)) {
    throw new Error(`lateralYd must be in (0, ${FIELD_WIDTH_YD / 2}] (got ${lateralYd})`)
  }
  if (![losY, aheadYd, behindYd].every(Number.isFinite) || aheadYd < 0 || behindYd < 0 || aheadYd + behindYd <= 0) {
    throw new Error('local viewport needs finite losY and non-negative ahead/behind yards with a positive total')
  }
  const ymin = losY - behindYd
  const ymax = losY + aheadYd
  if (ymin < 0 || ymax > FIELD_LENGTH_YD) {
    throw new Error(`local viewport y range ${ymin}..${ymax} exceeds the field 0..${FIELD_LENGTH_YD}`)
  }
  if (lateralYd !== undefined) {
    return { xmin: FIELD_WIDTH_YD / 2 - lateralYd, xmax: FIELD_WIDTH_YD / 2 + lateralYd, ymin, ymax }
  }
  return { xmin: 0, xmax: FIELD_WIDTH_YD, ymin, ymax }
}
