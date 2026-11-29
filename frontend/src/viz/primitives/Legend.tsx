// Legend: rendered outside the SVG layer stack. Each entry has a shape swatch
// AND a visible text label so meaning never relies on color alone.
// Labels are React text nodes. Minimal for now; extended in phase 26.
import type { MarkerShape, Provenance } from '../core/types'
import { MarkerShapeGlyph, type Tone } from './Marker'

export interface LegendEntry {
  label: string
  shape: MarkerShape
  tone?: Tone
}

export interface LegendProps {
  entries: LegendEntry[]
  provenance?: Provenance
}

export function Legend({ entries, provenance }: LegendProps) {
  return (
    <ul className="viz-legend" aria-label="Legend">
      {entries.map((e, i) => (
        <li key={`${i}-${e.label}`} className="viz-legend-item">
          <svg className="viz-field viz-legend-swatch" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
            <MarkerShapeGlyph shape={e.shape} cx={8} cy={8} r={5} tone={e.tone ?? 'primary'} />
          </svg>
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
