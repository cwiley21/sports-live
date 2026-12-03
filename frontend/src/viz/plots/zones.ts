// Zone assignment and aggregation. Pure, neutral logic shared by every plot.

export interface ZoneRegion {
  id: string
  contains(x: number, y: number): boolean
}

export interface ZoneStat {
  id: string
  numerator: number
  denominator: number
  /** numerator / denominator after summing; null when nothing was attempted. */
  rate: number | null
  sampleSize: number
}

/** Id of the first region containing the point, else null. */
export function assignZone(p: { x: number; y: number }, regions: readonly ZoneRegion[]): string | null {
  if (!Number.isFinite(p.x) || !Number.isFinite(p.y)) return null
  for (const r of regions) if (r.contains(p.x, p.y)) return r.id
  return null
}

export function assignZones<E>(
  events: readonly E[],
  regions: readonly ZoneRegion[],
  locate: (e: E) => { x: number; y: number },
): { byZone: Map<string, E[]>; unassigned: E[] } {
  const byZone = new Map<string, E[]>()
  const unassigned: E[] = []
  for (const e of events) {
    const id = assignZone(locate(e), regions)
    if (id === null) {
      unassigned.push(e)
      continue
    }
    const list = byZone.get(id)
    if (list) list.push(e)
    else byZone.set(id, [e])
  }
  return { byZone, unassigned }
}

function stat(id: string, numerator: number, denominator: number): ZoneStat {
  // A success count above the attempt count is invalid input; clamp so a rate never exceeds 1.
  numerator = Math.min(numerator, denominator)
  return {
    id,
    numerator,
    denominator,
    rate: denominator > 0 ? numerator / denominator : null,
    sampleSize: denominator,
  }
}

export function aggregateZones<E>(
  regionIds: readonly string[],
  byZone: ReadonlyMap<string, readonly E[]>,
  isSuccess: (e: E) => boolean,
): ZoneStat[] {
  return regionIds.map((id) => {
    const list = byZone.get(id) ?? []
    let num = 0
    for (const e of list) if (isSuccess(e)) num += 1
    return stat(id, num, list.length)
  })
}

function count(n: number): number {
  return Number.isFinite(n) && n > 0 ? n : 0
}

export function fromGroupedZones(rows: readonly { id: string; numerator: number; denominator: number }[]): ZoneStat[] {
  const merged = new Map<string, { n: number; d: number }>()
  for (const r of rows) {
    const cur = merged.get(r.id) ?? { n: 0, d: 0 }
    cur.n += count(r.numerator)
    cur.d += count(r.denominator)
    merged.set(r.id, cur)
  }
  return Array.from(merged, ([id, v]) => stat(id, v.n, v.d))
}

export function isSmallSample(s: Pick<ZoneStat, 'sampleSize'>, minSample: number): boolean {
  return s.sampleSize > 0 && s.sampleSize < minSample
}
