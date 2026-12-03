// Legend: rendered outside the SVG layer stack. Each entry has a swatch AND a
// visible text label so meaning never relies on color alone.
// Labels are React text nodes. Entries are a backward-compatible union: the
// original {label, shape, tone} marker form is still valid; `kind` selects the
// chip, band, size-key, missing and dashed swatches added in phase 26.
import type { CSSProperties } from 'react'
import type { MarkerShape, Provenance, Surface } from '../core/types'
import { MarkerShapeGlyph, type Tone } from './Marker'
import { hexVertices, HEX_RADIUS_FT } from '../plots/hexbin'

export interface MarkerLegendEntry {
  kind?: 'marker'
  label: string
  shape: MarkerShape
  tone?: Tone
}
/** Flat color swatch from a CSS custom property name such as `--viz-wood`. */
export interface ChipLegendEntry {
  kind: 'chip'
  label: string
  cssVar: string
}
/** Density step 1 to 5 with an ink outline. */
export interface BandLegendEntry {
  kind: 'band'
  label: string
  step: number
}
/** A hex of the given drawn radius (court feet); the label carries the count. */
export interface SizeKeyLegendEntry {
  kind: 'size-key'
  label: string
  radiusFt: number
}
/** No fill, a dash glyph: the value is missing. */
export interface MissingLegendEntry {
  kind: 'missing'
  label: string
}
/** Dashed outline swatch (small-sample marker). */
export interface DashedLegendEntry {
  kind: 'dashed'
  label: string
}
export type LegendEntry =
  | MarkerLegendEntry
  | ChipLegendEntry
  | BandLegendEntry
  | SizeKeyLegendEntry
  | MissingLegendEntry
  | DashedLegendEntry

export interface LegendProps {
  entries: LegendEntry[]
  provenance?: Provenance
  /** Surface the swatch chip sits on; default football. */
  surface?: Surface
}

const SWATCH_CLASS: Record<Surface, string> = {
  football: 'viz-field viz-legend-swatch viz-chip-football',
  basketball: 'viz-legend-swatch viz-chip-basketball',
  baseball: 'viz-legend-swatch viz-chip-baseball',
  'strike-zone': 'viz-legend-swatch viz-chip-strike-zone',
}

const CSS_VAR = /^--[A-Za-z0-9-]+$/

function Swatch({ entry, surface }: { entry: LegendEntry; surface: Surface }) {
  switch (entry.kind) {
    case 'chip': {
      const style: CSSProperties | undefined = CSS_VAR.test(entry.cssVar)
        ? { backgroundColor: `var(${entry.cssVar})` }
        : undefined
      return <span className="viz-legend-chip" style={style} aria-hidden="true" />
    }
    case 'band': {
      const step = Math.min(5, Math.max(1, Math.round(entry.step) || 1))
      return <span className={`viz-density-swatch viz-density-swatch--${step}`} aria-hidden="true" />
    }
    case 'size-key': {
      const r = Math.min(7.5, Math.max(1.5, (entry.radiusFt / HEX_RADIUS_FT) * 7.5))
      const d = hexVertices({ x: 8, y: 8 }, r)
        .map((v) => `${v.x.toFixed(2)},${v.y.toFixed(2)}`)
        .join('L')
      return (
        <svg className="viz-legend-swatch viz-legend-swatch--size" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
          <path className="viz-hex" d={`M${d}Z`} />
        </svg>
      )
    }
    case 'missing':
      return (
        <span className="viz-legend-missing" aria-hidden="true">
          {'—'}
        </span>
      )
    case 'dashed':
      return <span className="viz-legend-dashed" aria-hidden="true" />
    default:
      return (
        <svg className={SWATCH_CLASS[surface]} viewBox="0 0 16 16" aria-hidden="true" focusable="false">
          <MarkerShapeGlyph shape={entry.shape} cx={8} cy={8} r={5} tone={entry.tone ?? 'primary'} />
        </svg>
      )
  }
}

export function Legend({ entries, provenance, surface = 'football' }: LegendProps) {
  return (
    <ul className="viz-legend" aria-label="Legend">
      {entries.map((e, i) => (
        <li key={`${i}-${e.label}`} className="viz-legend-item">
          <Swatch entry={e} surface={surface} />
          <span className="viz-legend-label">{e.label}</span>
        </li>
      ))}
      {provenance === 'illustrative' ? (
        <li className="viz-legend-item">
          <span className="viz-badge">Illustrative</span>
        </li>
      ) : null}
    </ul>
  )
}
