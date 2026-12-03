// Illustrative coverage shells for the coverage-aware pass-rush comparison (COV-02).
// Positions are typical alignment for a coverage name, not tracked players. The Cover 6,
// Cover 9 and 2-Man role maps are researcher defaults pending the owner's /dev/viz review
// (plan 13). Nothing here is derived from API data; the only input is an optional lateral
// ball shift, handled exactly as buildPassRushScene does.
// Local yards: LOS y = 0, downfield positive, x lateral. Zone rectangles are [x0, x1] x [y0, y1].
import type { MarkersLayer, Point, Scene, VectorsLayer } from '../core/types'
import { fieldBounds } from '../surfaces/footballGeometry'
import {
  BALL_Y, COVERAGE, DL_X, OFFENSE, PASS_RUSH_COUNTS, PASS_RUSH_VIEWPORT, SLOT_COVERAGE, world,
  type PassRushVariant, type Spot,
} from './passRushTemplate'

export type CoverageShellKey = 'cover-0' | 'cover-1' | 'cover-2' | '2-man' | 'cover-3' | 'cover-4' | 'cover-6' | 'cover-9'

export const COVERAGE_SHELL_KEYS: readonly CoverageShellKey[] = [
  'cover-0', 'cover-1', 'cover-2', '2-man', 'cover-3', 'cover-4', 'cover-6', 'cover-9',
]

export const COVERAGE_SHELL_LABELS: Record<CoverageShellKey, string> = {
  'cover-0': 'Cover 0',
  'cover-1': 'Cover 1',
  'cover-2': 'Cover 2',
  '2-man': '2-Man',
  'cover-3': 'Cover 3',
  'cover-4': 'Cover 4',
  'cover-6': 'Cover 6',
  'cover-9': 'Cover 9',
}

export function isShellKey(k: string): k is CoverageShellKey {
  return (COVERAGE_SHELL_KEYS as readonly string[]).includes(k)
}

export interface ShellZone { id: string; defender: string; name: string | null; deep: boolean; points: Point[] }
export interface ShellManLine { id: string; defender: string; target: string; points: [Point, Point] }
export interface CoverageShell {
  coverage: CoverageShellKey
  variant: PassRushVariant
  scene: Scene
  zones: ShellZone[]
  manLines: ShellManLine[]
  counts: { rushers: number; coverage: number; total: 11 }
}
export interface CoverageShellOpts {
  /** Lateral yards from field center for the ball (and the formation). Non-finite or absent keeps the center. */
  ballLateral?: number | null
}

type Rect = { x0: number; x1: number; y0: number; y1: number; name: string | null; deep: boolean }
const deep = (x0: number, x1: number, name: string): Rect => ({ x0, x1, y0: 7, y1: 15, name, deep: true })
const under = (x0: number, x1: number, y0: number): Rect => ({ x0, x1, y0, y1: 7, name: null, deep: false })

const ZONES = {
  halfL: deep(-20, 0, 'Deep half'),
  halfR: deep(0, 20, 'Deep half'),
  thirdL: deep(-20, -6.67, 'Deep third'),
  thirdM: deep(-6.67, 6.67, 'Deep third'),
  thirdR: deep(6.67, 20, 'Deep third'),
  middle: deep(-6.67, 6.67, 'Deep middle'),
  q1: deep(-20, -10, 'Deep quarter'),
  q2: deep(-10, 0, 'Deep quarter'),
  q3: deep(0, 10, 'Deep quarter'),
  q4: deep(10, 20, 'Deep quarter'),
  flatL: under(-20, -10, 0),
  flatR: under(10, 20, 0),
  hookL: under(-10, -3, 2),
  hookM: under(-3, 3, 2),
  hookR: under(3, 10, 2),
} as const
type ZoneKey = keyof typeof ZONES

type Role = { zone: ZoneKey } | { man: string }
interface ShellDef {
  /** Position overrides in local yards; any defender not listed keeps the phase 23 default spot. */
  pos: Record<string, [number, number]>
  roles: Record<string, Role>
}

// Derived from the phase 23 spots so the two cannot drift apart.
export const DEFAULT_POS: Record<string, [number, number]> = Object.fromEntries(
  [...COVERAGE, SLOT_COVERAGE].map((s) => [s.id, [s.x, s.y] as [number, number]]),
)

export const SHELLS: Record<CoverageShellKey, ShellDef> = {
  'cover-0': {
    pos: { 'D-S1': [-14, 6], 'D-S2': [14, 6], 'D-SLOT': [-3, 4] },
    roles: {
      'D-CB1': { man: 'O-WR1' }, 'D-S1': { man: 'O-WR2' }, 'D-S2': { man: 'O-WR3' },
      'D-CB2': { man: 'O-WR4' }, 'D-SLOT': { man: 'O-RB' },
    },
  },
  'cover-1': {
    pos: { 'D-S1': [0, 14], 'D-S2': [9, 8] },
    roles: {
      'D-S1': { zone: 'middle' }, 'D-CB1': { man: 'O-WR1' }, 'D-SLOT': { man: 'O-WR2' },
      'D-LB2': { man: 'O-WR3' }, 'D-CB2': { man: 'O-WR4' }, 'D-LB1': { man: 'O-RB' },
    },
  },
  'cover-2': {
    pos: { 'D-SLOT': [0, 5] },
    roles: {
      'D-S1': { zone: 'halfL' }, 'D-S2': { zone: 'halfR' }, 'D-CB1': { zone: 'flatL' }, 'D-CB2': { zone: 'flatR' },
      'D-LB1': { zone: 'hookL' }, 'D-SLOT': { zone: 'hookM' }, 'D-LB2': { zone: 'hookR' },
    },
  },
  '2-man': {
    pos: {},
    roles: {
      'D-S1': { zone: 'halfL' }, 'D-S2': { zone: 'halfR' }, 'D-CB1': { man: 'O-WR1' }, 'D-SLOT': { man: 'O-WR2' },
      'D-LB1': { man: 'O-RB' }, 'D-LB2': { man: 'O-WR3' }, 'D-CB2': { man: 'O-WR4' },
    },
  },
  'cover-3': {
    pos: { 'D-CB1': [-15, 8], 'D-S1': [0, 14], 'D-CB2': [15, 8], 'D-SLOT': [-14, 3], 'D-S2': [14, 3] },
    roles: {
      'D-CB1': { zone: 'thirdL' }, 'D-S1': { zone: 'thirdM' }, 'D-CB2': { zone: 'thirdR' },
      'D-SLOT': { zone: 'flatL' }, 'D-S2': { zone: 'flatR' }, 'D-LB1': { zone: 'hookL' }, 'D-LB2': { zone: 'hookR' },
    },
  },
  'cover-4': {
    pos: { 'D-CB1': [-15, 9], 'D-S1': [-5, 11], 'D-S2': [5, 11], 'D-CB2': [15, 9], 'D-SLOT': [0, 5] },
    roles: {
      'D-CB1': { zone: 'q1' }, 'D-S1': { zone: 'q2' }, 'D-S2': { zone: 'q3' }, 'D-CB2': { zone: 'q4' },
      'D-LB1': { zone: 'hookL' }, 'D-SLOT': { zone: 'hookM' }, 'D-LB2': { zone: 'hookR' },
    },
  },
  'cover-6': {
    pos: { 'D-CB1': [-15, 9], 'D-S1': [-5, 11], 'D-S2': [9, 11], 'D-SLOT': [0, 5] },
    roles: {
      'D-CB1': { zone: 'q1' }, 'D-S1': { zone: 'q2' }, 'D-S2': { zone: 'halfR' }, 'D-CB2': { zone: 'flatR' },
      'D-LB1': { zone: 'hookL' }, 'D-SLOT': { zone: 'hookM' }, 'D-LB2': { zone: 'hookR' },
    },
  },
  'cover-9': {
    pos: {},
    roles: {
      'D-S1': { zone: 'halfL' }, 'D-S2': { zone: 'halfR' }, 'D-CB1': { zone: 'flatL' }, 'D-CB2': { zone: 'flatR' },
      'D-LB1': { zone: 'hookL' }, 'D-LB2': { zone: 'hookR' }, 'D-SLOT': { man: 'O-WR2' },
    },
  },
}

export function buildCoverageShell(key: CoverageShellKey, variant: PassRushVariant, opts?: CoverageShellOpts): CoverageShell {
  const raw = opts?.ballLateral
  const hasBall = typeof raw === 'number' && Number.isFinite(raw)
  const shift = hasBall ? raw : 0
  const five = variant === 'five_plus'
  const counts = PASS_RUSH_COUNTS[variant]
  const def = SHELLS[key]

  const at = (id: string): [number, number] => def.pos[id] ?? DEFAULT_POS[id]
  const cross = (id: string, [x, y]: [number, number], group = 'defense'): Spot => ({ id, x, y, shape: 'cross', group })
  const dl: Spot[] = DL_X.map((x, i) => cross(`D-DL${i + 1}`, [x, 2.5]))
  const slot: Spot = five ? cross('D-SLOT', [-6.25, 2.5], 'extra-rusher') : cross('D-SLOT', at('D-SLOT'))
  const coverage = ['D-LB1', 'D-LB2', 'D-CB1', 'D-CB2', 'D-S1', 'D-S2'].map((id) => cross(id, at(id)))
  const spots = [...OFFENSE, ...dl, slot, ...coverage]

  const markers: MarkersLayer = {
    id: 'markers',
    type: 'markers',
    provenance: 'illustrative',
    items: spots.map((s) => ({ id: s.id, at: world(s.x, s.y, shift), shape: s.shape, group: s.group })),
  }
  const rushers = five ? [...dl, slot] : dl
  const vectors: VectorsLayer = {
    id: 'rush',
    type: 'vectors',
    provenance: 'illustrative',
    items: rushers.map((s) => ({
      id: `R-${s.id}`,
      from: world(s.x, s.y, shift),
      to: world(s.x, -2, shift),
      group: s.group === 'extra-rusher' ? 'extra-rusher' : 'defense',
    })),
  }

  const spotById = new Map(spots.map((s) => [s.id, s]))
  const zones: ShellZone[] = []
  const manLines: ShellManLine[] = []
  for (const s of coverage.concat(five ? [] : [slot])) {
    const role = def.roles[s.id]
    if (!role) continue
    if ('zone' in role) {
      const r = ZONES[role.zone]
      zones.push({
        id: `Z-${s.id}`,
        defender: s.id,
        name: r.name,
        deep: r.deep,
        points: [
          world(r.x0, r.y0, shift), world(r.x1, r.y0, shift), world(r.x1, r.y1, shift), world(r.x0, r.y1, shift),
        ],
      })
    } else {
      const t = spotById.get(role.man)!
      manLines.push({
        id: `M-${s.id}`,
        defender: s.id,
        target: t.id,
        points: [world(s.x, s.y, shift), world(t.x, t.y, shift)],
      })
    }
  }

  const layers: Scene['layers'] = [markers, vectors]
  if (hasBall) {
    layers.push({
      id: 'ball',
      type: 'markers',
      provenance: 'illustrative',
      items: [{ id: 'BALL', at: world(shift, BALL_Y), shape: 'dot', group: 'ball', label: 'Ball spot' }],
    })
  }

  const label = COVERAGE_SHELL_LABELS[key]
  const scene: Scene = {
    id: `coverage-${key}-${variant}`,
    surface: 'football',
    provenance: 'illustrative',
    title: `${counts.rushers} rushers, ${counts.coverage} in coverage`,
    description: `${counts.rushers} rushers, ${counts.coverage} in coverage: typical ${label} alignment, not tracked.`,
    bounds: fieldBounds({ kind: 'full' }),
    viewport: fieldBounds(PASS_RUSH_VIEWPORT),
    layers,
  }
  return { coverage: key, variant, scene, zones, manLines, counts: { rushers: counts.rushers, coverage: counts.coverage, total: 11 } }
}
