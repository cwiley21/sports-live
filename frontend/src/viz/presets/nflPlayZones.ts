// NFL depth-band adapter. Headless: no React and no visuals (there is no new NFL visual in this phase).
// It exists to prove that football zone statistics run through the same shared zone code as the NBA
// shot chart: bands are ZoneRegions, assignment is assignZones, counting is aggregateZones.

import { aggregateZones, assignZones } from '../plots/zones'
import type { ZoneRegion, ZoneStat } from '../plots/zones'

export interface NflThrow {
  /** Air yards beyond the line of scrimmage. */
  airYards: number
  completed: boolean
}

const band = (id: string, lo: number, hi: number): ZoneRegion => ({
  id,
  // Half-open [lo, hi): a throw exactly on a boundary belongs to the deeper band.
  contains: (_x, y) => y >= lo && y < hi,
})

/** Ordered depth bands over world y (air yards). x is ignored. */
export const NFL_DEPTH_BANDS: readonly ZoneRegion[] = [
  // Throws behind the line of scrimmage (screens, negative air yards) get their own band so they are
  // never silently excluded from the completion rates.
  band('Behind line', Number.NEGATIVE_INFINITY, 0),
  band('0-5', 0, 5),
  band('5-10', 5, 10),
  band('10-15', 10, 15),
  band('15-20', 15, 20),
  band('20+', 20, Number.POSITIVE_INFINITY),
]

export function nflDepthBandStats(events: readonly NflThrow[]): ZoneStat[] {
  const { byZone } = assignZones(events, NFL_DEPTH_BANDS, (e) => ({ x: 0, y: e.airYards }))
  return aggregateZones(
    NFL_DEPTH_BANDS.map((b) => b.id),
    byZone,
    (e) => e.completed,
  )
}

const t = (airYards: number, completed: boolean): NflThrow => ({ airYards, completed })

/**
 * SYNTHETIC fixture (not real play data): 24 throws.
 * Expected completions over attempts per band: 0-5 4/6, 5-10 3/6, 10-15 2/5, 15-20 1/4, 20+ 1/3.
 */
export const NFL_DEPTH_FIXTURE: readonly NflThrow[] = [
  t(0, true), t(1.5, true), t(2.5, true), t(3, true), t(4, false), t(4.9, false),
  t(5, true), t(6, true), t(7, true), t(8, false), t(9, false), t(9.99, false),
  t(10, true), t(12, true), t(13, false), t(14, false), t(14.9, false),
  t(15, true), t(16, false), t(18, false), t(19.5, false),
  t(20, true), t(25, false), t(40, false),
]
