// Pure NBA shot scene builder (REG-02). No React, no component imports: the component supplies already
// resolved values (prepared shots, hex bins and max, and the label line formatter). Rates, binning and
// zone assignment stay in the shared functions this file composes.
import type { ShotZone } from '../../api/nbaAnalytics'
import type { AnnotatedHexBin } from '../plots/hexbin'
import type { SceneSpec, ZoneSpecCell } from '../core/sceneSpec'
import {
  NBA_SMALL_SAMPLE,
  NBA_ZONE_SHAPES,
  nbaZoneShape,
  nbaZoneStats,
  zoneOpacity,
  zoneTone,
} from './nbaShotChart'
import type { NbaZoneShape, PreparedNbaShots } from './nbaShotChart'
import { isSmallSample } from '../plots/zones'

export type ShotView = 'zones' | 'points' | 'hex'

export type ZoneLines = NonNullable<ZoneSpecCell['label']>['lines']
/** Builds the label lines for one zone. Supplied by the component so formatting stays outside the preset. */
export type ZoneLinesFor = (shape: NbaZoneShape, zone: ShotZone, small: boolean) => ZoneLines

/** One spec cell per drawable zone with data, in NBA_ZONE_SHAPES order, with no interaction state. */
export function buildNbaZoneCells(zones: readonly ShotZone[], linesFor: ZoneLinesFor): ZoneSpecCell[] {
  const stats = new Map(nbaZoneStats(zones).map((s) => [s.id, s]))
  const out: ZoneSpecCell[] = []
  for (const zone of zones) {
    if (zone.fga < 1) continue
    const shape = nbaZoneShape(zone.zone)
    if (!shape) continue
    const stat = stats.get(zone.zone)
    const small = stat ? isSmallSample(stat, NBA_SMALL_SAMPLE) : false
    out.push({
      id: zone.zone,
      d: shape.d,
      evenOdd: shape.evenOdd,
      tone: zoneTone(zone.delta),
      opacity: zoneOpacity(zone.delta),
      label: {
        x: shape.label.x,
        y: shape.label.y,
        anchor: shape.label.anchor,
        leader: shape.label.leader,
        lines: linesFor(shape, zone, small),
      },
    })
  }
  const order = new Map(NBA_ZONE_SHAPES.map((s, i) => [s.zone, i]))
  return out.sort((a, b) => (order.get(a.id) ?? 0) - (order.get(b.id) ?? 0))
}

export interface NbaSceneInput {
  view: ShotView
  zones: readonly ShotZone[]
  linesFor: ZoneLinesFor
  /** Output of prepareNbaShots (out-of-court shots already dropped). */
  prepared: PreparedNbaShots
  /** Hex bins and shared maximum, resolved by the caller. */
  hex: { bins: AnnotatedHexBin[]; nmax: number }
}

export function buildNbaScene(input: NbaSceneInput): SceneSpec {
  const { view, zones, linesFor, prepared, hex } = input
  if (view === 'hex') {
    return {
      surface: 'basketball',
      layers: [
        { type: 'hex', bins: hex.bins, nmax: hex.nmax, minSample: NBA_SMALL_SAMPLE },
        { type: 'legend', variant: 'hex', nmax: hex.nmax },
      ],
    }
  }
  if (view === 'points') {
    // Misses are the secondary set, drawn first (underneath), as before.
    return {
      surface: 'basketball',
      layers: [
        { type: 'points', primary: prepared.makes, secondary: prepared.misses },
        { type: 'legend', variant: 'points' },
      ],
    }
  }
  return {
    surface: 'basketball',
    layers: [
      { type: 'zone', cells: buildNbaZoneCells(zones, linesFor) },
      { type: 'legend', variant: 'zones' },
    ],
  }
}
