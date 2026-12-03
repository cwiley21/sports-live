import { Legend, NBA_SMALL_SAMPLE, hexRadiusFor } from '../../viz';
import type { ShotView } from '../../viz';

// Legend for the shot chart, rendered outside the court svg. Every swatch has visible text, so color is
// never the only cue. All text is React text nodes.

const SCALE_STEPS: { tone: 'below' | 'above'; opacity: number }[] = [
  { tone: 'below', opacity: 0.67 },
  { tone: 'below', opacity: 0.4 },
  { tone: 'below', opacity: 0.12 },
  { tone: 'above', opacity: 0.4 },
  { tone: 'above', opacity: 0.67 },
];

function ZoneScale() {
  return (
    <svg
      className="viz-legend-swatch viz-chip-basketball viz-legend-scale"
      viewBox="0 0 100 16"
      width={100}
      height={16}
      aria-hidden="true"
      focusable="false"
    >
      {SCALE_STEPS.map((s, i) => (
        <rect
          key={i}
          x={i * 20}
          y={0}
          width={20}
          height={16}
          className={`viz-zone viz-zone--${s.tone}`}
          style={{ fillOpacity: s.opacity, animation: 'none' }}
        />
      ))}
    </svg>
  );
}

export function NbaShotLegend({ view, nmax = 1 }: { view: ShotView; nmax?: number }) {
  if (view === 'hex') {
    const top = Math.max(1, nmax);
    return (
      <>
        <Legend
          surface="basketball"
          entries={[
            { kind: 'chip', label: 'Hex size: shots taken. Bigger hex, more shots. Size only, no color.', cssVar: '--viz-hex' },
            { kind: 'size-key', label: '1 shot', radiusFt: hexRadiusFor(1, top) },
            { kind: 'size-key', label: top === 1 ? '1 shot' : `${top} shots`, radiusFt: hexRadiusFor(top, top) },
            { kind: 'dashed', label: `Dashed outline: fewer than ${NBA_SMALL_SAMPLE} shots. Shown, not hidden.` },
            { kind: 'missing', label: 'Not drawn: no shots.' },
          ]}
        />
        <p className="axn-hex__glyphs">
          ▲ above league, ▼ below league, in percentage points (pts). Shown on focus or tap.
        </p>
      </>
    );
  }
  if (view === 'points') {
    return (
      <ul className="viz-legend viz-legend--court" aria-label="Legend">
        <li className="viz-legend-item">
          <svg className="viz-legend-swatch viz-chip-basketball" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
            <circle className="viz-scatter-filled" cx={8} cy={8} r={5} strokeWidth={1} />
          </svg>
          <span className="viz-legend-label">Make</span>
        </li>
        <li className="viz-legend-item">
          <svg className="viz-legend-swatch viz-chip-basketball" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
            <g className="viz-scatter-cross">
              <line className="viz-scatter-cross-halo" x1={3} y1={3} x2={13} y2={13} />
              <line className="viz-scatter-cross-halo" x1={3} y1={13} x2={13} y2={3} />
              <line className="viz-scatter-cross-stroke" x1={3} y1={3} x2={13} y2={13} />
              <line className="viz-scatter-cross-stroke" x1={3} y1={13} x2={13} y2={3} />
            </g>
          </svg>
          <span className="viz-legend-label">Miss</span>
        </li>
      </ul>
    );
  }
  return (
    <ul className="viz-legend viz-legend--court" aria-label="Legend">
      <li className="viz-legend-item">
        <span className="viz-legend-label">Compared with league FG%</span>
      </li>
      <li className="viz-legend-item">
        <span className="viz-legend-label">10 pts or more below</span>
        <ZoneScale />
        <span className="viz-legend-label">Near league</span>
        <span className="viz-legend-label">10 pts or more above</span>
      </li>
      <li className="viz-legend-item">
        <span className="viz-legend-label">Solid outline: above league. Dashed outline: below league.</span>
      </li>
      <li className="viz-legend-item">
        <span className="viz-legend-label">Italic value: fewer than 20 shots.</span>
      </li>
      <li className="viz-legend-item">
        <span className="viz-legend-label">Not shaded: no shots.</span>
      </li>
      <li className="viz-legend-item">
        <span className="viz-legend-label">Shading shows the gap to league FG%. Darker is a larger gap.</span>
      </li>
    </ul>
  );
}
