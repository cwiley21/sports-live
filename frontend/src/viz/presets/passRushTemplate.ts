// Illustrative 11v11 shotgun alignment for the 4 vs 5+ pass-rush comparison.
// Template coordinates are yards: line of scrimmage at y = 0, downfield positive,
// lateral axis centred at x = 0. Both variants come from this one builder, so the
// 5+ scene differs from the 4 scene only in where D-SLOT stands.
import type { LegendEntry } from '../primitives/Legend'
import type { MarkersLayer, Point, Scene, VectorsLayer } from '../core/types'
import { FIELD_WIDTH_YD, fieldBounds, type FieldViewport } from '../surfaces/footballGeometry'

export type PassRushVariant = 'four' | 'five_plus'

const LOS_Y = 60

export const PASS_RUSH_VIEWPORT: FieldViewport = { kind: 'local', losY: LOS_Y, aheadYd: 15, behindYd: 8, lateralYd: 20 }

/** Legend and 5+ caption shared by every pass-rush comparison (team page, matchups, playground). */
export const PASS_RUSH_LEGEND: LegendEntry[] = [
  { label: 'Offense', shape: 'circle', tone: 'secondary' },
  { label: 'Defense', shape: 'cross', tone: 'muted' },
  { label: 'Rush arrow', shape: 'dot', tone: 'secondary' },
  { label: 'Extra rusher', shape: 'cross', tone: 'primary' },
]

export const PASS_RUSH_CAPTION_B = 'Example of the 5+ rusher category, not a reconstruction of any play.'

export const PASS_RUSH_COUNTS = {
  four: { rushers: 4, coverage: 7 },
  five_plus: { rushers: 5, coverage: 6 },
} as const

type Shape = 'circle' | 'cross'
interface Spot { id: string; x: number; y: number; shape: Shape; group: string }

const world = (x: number, y: number): Point => ({ x: FIELD_WIDTH_YD / 2 + x, y: LOS_Y + y })

const OFFENSE: Spot[] = [
  { id: 'O-QB', x: 0, y: -5 },
  { id: 'O-RB', x: -3, y: -6 },
  ...[-5, -2.5, 0, 2.5, 5].map((x, i) => ({ id: `O-OL${i + 1}`, x, y: 0 })),
  ...[-18, -12, 12, 18].map((x, i) => ({ id: `O-WR${i + 1}`, x, y: 0 })),
].map((s) => ({ ...s, shape: 'circle' as const, group: 'offense' }))

// DL line up over the gaps between the five OL (OL at -5, -2.5, 0, 2.5, 5).
const DL_X = [-3.75, -1.25, 1.25, 3.75]

const COVERAGE: Spot[] = [
  { id: 'D-LB1', x: -7.5, y: 5 },
  { id: 'D-LB2', x: 7.5, y: 5 },
  { id: 'D-CB1', x: -18, y: 2.5 },
  { id: 'D-CB2', x: 18, y: 2.5 },
  { id: 'D-S1', x: -9, y: 11 },
  { id: 'D-S2', x: 9, y: 11 },
].map((s) => ({ ...s, shape: 'cross' as const, group: 'defense' }))

export function buildPassRushScene(variant: PassRushVariant): Scene {
  const five = variant === 'five_plus'
  const counts = PASS_RUSH_COUNTS[variant]
  const dl: Spot[] = DL_X.map((x, i) => ({ id: `D-DL${i + 1}`, x, y: 2.5, shape: 'cross', group: 'defense' }))
  const slot: Spot = five
    ? { id: 'D-SLOT', x: -6.25, y: 2.5, shape: 'cross', group: 'extra-rusher' }
    : { id: 'D-SLOT', x: -12, y: 4.5, shape: 'cross', group: 'defense' }

  const spots = [...OFFENSE, ...dl, slot, ...COVERAGE]
  const markers: MarkersLayer = {
    id: 'markers',
    type: 'markers',
    provenance: 'illustrative',
    items: spots.map((s) => ({ id: s.id, at: world(s.x, s.y), shape: s.shape, group: s.group })),
  }
  const rushers = five ? [...dl, slot] : dl
  const vectors: VectorsLayer = {
    id: 'rush',
    type: 'vectors',
    provenance: 'illustrative',
    items: rushers.map((s) => ({
      id: `R-${s.id}`,
      from: world(s.x, s.y),
      to: world(s.x, -2),
      group: s.group === 'extra-rusher' ? 'extra-rusher' : 'defense',
    })),
  }

  return {
    id: `pass-rush-${variant}`,
    surface: 'football',
    provenance: 'illustrative',
    title: `${counts.rushers} rushers, ${counts.coverage} in coverage`,
    description: `${counts.rushers} rushers, ${counts.coverage} in coverage: illustrative alignment`,
    bounds: fieldBounds({ kind: 'full' }),
    viewport: fieldBounds(PASS_RUSH_VIEWPORT),
    layers: [markers, vectors],
  }
}
