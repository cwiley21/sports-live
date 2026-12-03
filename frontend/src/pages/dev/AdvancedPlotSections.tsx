// Dev-only playground sections for the advanced plots (ADV-01, ADV-02, ADV-03). Registered through VizPlayground,
// which App.tsx imports only when import.meta.env.DEV. Every shot here is a seeded synthetic fixture.
import { useId, useMemo, useState } from 'react';
import {
  BasketballCourt, ComparisonLayout, Legend, NBA_SMALL_SAMPLE, createCategoricalScale, createDivergingScale,
  createSequentialScale, prepareNbaShots, sanitizeId,
} from '../../viz';
import type { ScaleLegendEntry, ScaleStyle } from '../../viz';
import { DensityPlot } from '../../viz/plots/DensityPlot';
import { DENSITY_CONFIG, peakDensity } from '../../viz/plots/density';
import { NbaShotChart } from '../../components/nba/NbaShotChart';
import { buildHexView } from '../../components/nba/nbaHexModel';
import { HEX_LEAGUE_SAMPLE, HEX_SAMPLES, HEX_SAMPLE_KEYS, type HexSampleKey } from '../../dev-fixtures/advancedPlotFixtures';
import { makeCourtZonesFixture } from '../../dev-fixtures/crossSportFixtures';
import type { ShotPoint } from '../../api/nbaAnalytics';
import { Section } from './Section';

const ZONES = makeCourtZonesFixture();
const KEY_LABEL: Record<HexSampleKey, string> = {
  empty: 'Empty', sparse: 'Sparse (12 shots)', identical: 'Identical (40 shots, one spot)',
  dense: 'Dense (2,500 shots)', invalid: 'Invalid (mixed with unusable values)',
};

export const DENSITY_HEADING = 'Shot concentration (not efficiency)';
export const DENSITY_TAG_ABSOLUTE = 'Absolute: shots per sq ft';
export const DENSITY_TAG_NORMALIZED = "Normalized: share of the panel's peak";
export const DENSITY_NOTE = 'Shows where shots are taken, not how well they are made.';
export const DENSITY_NOT_SHADED = 'Not shaded: below the lowest band. Missing data is not shaded either.';

const dropText = (dropped: number) => `${dropped} invalid or off-court ${dropped === 1 ? 'shot' : 'shots'} dropped.`;

// ----------------------------------------------------------------------------- Hexbin

export function HexbinSection() {
  return (
    <Section id="sec-hexbin" title="Hexbin (NBA court)">
      <div className="viz-pg-stack viz-pg-wrap">
        {HEX_SAMPLE_KEYS.map((k) => {
          const dropped = prepareNbaShots(HEX_SAMPLES[k]).dropped;
          return (
            <div key={k} className="viz-pg-fixture" data-testid={`hex-${k}`}>
              <h3 className="viz-pg-h3">{KEY_LABEL[k]}</h3>
              <NbaShotChart zones={ZONES} points={HEX_SAMPLES[k]} view="hex" name={`Synthetic ${k} sample`} season="2099-00" />
              {k === 'invalid' ? <p className="viz-pg-note" data-testid="hex-invalid-dropped">{dropText(dropped)}</p> : null}
            </div>
          );
        })}
      </div>
    </Section>
  );
}

// ----------------------------------------------------------------------------- Hex comparison

/** The one place the shared-grid player-versus-league comparison lives. Production Hex is a single panel. */
export function HexComparisonSection() {
  const nmax = useMemo(
    () => Math.max(buildHexView(ZONES, HEX_SAMPLES.dense).nmax, buildHexView(ZONES, HEX_LEAGUE_SAMPLE).nmax),
    [],
  );
  return (
    <Section id="sec-hex-comparison" title="Hex comparison">
      <p className="viz-pg-note">
        One grid and one size scale for both panels (largest hex: {nmax} shots). Shared-grid comparison is shown here
        only; the production Hex view is a single panel.
      </p>
      <ComparisonLayout>
        {([['Synthetic player', HEX_SAMPLES.dense], ['Synthetic league', HEX_LEAGUE_SAMPLE]] as const).map(([name, pts]) => (
          <div key={name} className="viz-comparison-panel viz-pg-panel--hex" data-testid={`hexcmp-${name.split(' ')[1]}`}>
            <h3 className="viz-comparison-title">{name}</h3>
            <NbaShotChart zones={ZONES} points={pts} view="hex" name={name} season="2099-00" hexSizeMax={nmax} />
          </div>
        ))}
      </ComparisonLayout>
    </Section>
  );
}

// ----------------------------------------------------------------------------- Density

interface DensityDisplayProps {
  name: string;
  points: readonly ShotPoint[];
  mode: 'absolute' | 'normalized';
  /** Shared peak (shots per sq ft) for absolute comparison panels. */
  peak?: number;
}

function fmtRate(v: number): string {
  return String(Number(v.toPrecision(2)));
}

function DensityDisplay({ name, points, mode, peak }: DensityDisplayProps) {
  const [band, setBand] = useState<number | null>(null);
  const prepared = useMemo(() => prepareNbaShots(points), [points]);
  const own = useMemo(() => peakDensity(prepared.drawn), [prepared]);
  const ref = mode === 'absolute' && peak != null && peak > 0 ? peak : own;
  const title = `${DENSITY_HEADING}, ${name}`;
  const summaryId = `${sanitizeId(useId())}-density-summary`;
  return (
    <div className="viz-pg-fixture viz-pg-density" data-testid="density-display">
      <h3 className="viz-pg-h3 viz-pg-density__heading">{DENSITY_HEADING}</h3>
      <p className="viz-pg-density__tag">{mode === 'absolute' ? DENSITY_TAG_ABSOLUTE : DENSITY_TAG_NORMALIZED}</p>
      <p className="viz-pg-note">{name}</p>
      {/* The wrapper is the single accessible name; the plot inside is presentational, so it carries no label (WR-05). */}
      <div className="axn-court" role="img" aria-label={`${title}. ${prepared.drawn.length} shots plotted.`} aria-describedby={summaryId}>
        <BasketballCourt
          title={title}
          description={title}
          decorative
          underlay={
            <DensityPlot
              points={prepared.drawn}
              mode={mode}
              peak={mode === 'absolute' ? peak : undefined}
              highlightBand={band}
            />
          }
        />
      </div>
      <p id={summaryId} className="viz-pg-note">
        {`${prepared.drawn.length} synthetic shots drawn as nested density bands; darker bands mean more shots per square foot.`}
      </p>
      {prepared.dropped > 0 ? <p className="viz-pg-note">{dropText(prepared.dropped)}</p> : null}
      <p className="viz-pg-note">{DENSITY_NOTE}</p>
      <ul className="viz-legend" aria-label="Density legend">
        {ref > 0
          ? DENSITY_CONFIG.fractions.map((f, i) => (
              <li key={f} className="viz-legend-item">
                <button
                  type="button"
                  className="viz-pg-swatch-btn"
                  data-band={i}
                  aria-pressed={band === i}
                  onFocus={() => setBand(i)}
                  onBlur={() => setBand(null)}
                  onClick={() => setBand(i)}
                >
                  <span className={`viz-density-swatch viz-density-swatch--${i + 1}`} aria-hidden="true" />
                  <span className="viz-legend-label">
                    {mode === 'absolute'
                      ? `${fmtRate(f * ref)} shots per sq ft or more`
                      : `${Math.round(f * 100)}% of the panel's peak or more`}
                  </span>
                </button>
              </li>
            ))
          : null}
        <li className="viz-legend-item"><span className="viz-legend-label">{DENSITY_NOT_SHADED}</span></li>
      </ul>
    </div>
  );
}

export function DensitySection() {
  const cmpPeak = useMemo(() => {
    const a = peakDensity(prepareNbaShots(HEX_SAMPLES.dense).drawn);
    const b = peakDensity(prepareNbaShots(HEX_LEAGUE_SAMPLE).drawn);
    return Math.max(a, b);
  }, []);
  return (
    <Section id="sec-density" title="Density">
      <p className="viz-pg-note">
        Bandwidth {DENSITY_CONFIG.bandwidthFt} ft; thresholds are {DENSITY_CONFIG.fractions.join(', ')} of the peak.
        Focus or tap a legend swatch to outline that band.
      </p>
      <div className="viz-pg-stack viz-pg-wrap">
        {HEX_SAMPLE_KEYS.map((k) => (
          <DensityDisplay key={k} name={KEY_LABEL[k]} points={HEX_SAMPLES[k]} mode="normalized" />
        ))}
      </div>
      <h3 className="viz-pg-h3">Comparison (absolute, shared peak {fmtRate(cmpPeak)} shots per sq ft)</h3>
      <div className="viz-pg-stack viz-pg-wrap" data-testid="density-pair">
        <DensityDisplay name="Synthetic player" points={HEX_SAMPLES.dense} mode="absolute" peak={cmpPeak} />
        <DensityDisplay name="Synthetic league" points={HEX_LEAGUE_SAMPLE} mode="absolute" peak={cmpPeak} />
      </div>
      <h3 className="viz-pg-h3">Single panel (normalized)</h3>
      <div className="viz-pg-stack viz-pg-wrap" data-testid="density-normalized">
        <DensityDisplay name="Synthetic player, normalized" points={HEX_SAMPLES.dense} mode="normalized" />
      </div>
    </Section>
  );
}

// ----------------------------------------------------------------------------- Shared scales

function ScaleLegend({ entries, label }: { entries: ScaleLegendEntry[]; label: string }) {
  return (
    <ul className="viz-legend" aria-label={label}>
      {entries.map((e, i) => (
        <li key={`${i}-${e.text}`} className="viz-legend-item">
          <span
            className="viz-pg-scale-swatch"
            data-kind={e.cssVar ? 'filled' : e.glyph === '—' ? 'missing' : 'unshaded'}
            style={e.cssVar ? { backgroundColor: `var(--viz-${e.cssVar})` } : undefined}
            aria-hidden="true"
          >
            {e.glyph ?? ''}
          </span>
          <span className="viz-legend-label">{e.text}</span>
        </li>
      ))}
    </ul>
  );
}

const DIVERGING_SAMPLES: (number | null)[] = [-14, -6, -2, 0, 0.03, 3, 8, 12, null];
const SEQUENTIAL_SAMPLES: (number | null)[] = [null, 0, 12, 30, 55, 90];
const CATEGORY_SAMPLES: (string | null)[] = ['hex', 'above', 'below', null];

function divergingText(s: ScaleStyle): string {
  if (s.value === null) return 'Missing (—): no value';
  if (s.glyph === null) return `${s.value.toFixed(1)} pts, level with league`;
  return `${s.glyph} ${s.value > 0 ? '+' : ''}${s.value.toFixed(1)} pts`;
}

export function ScalesSection() {
  const seq = useMemo(() => createSequentialScale({ max: 100, unit: ' shots' }), []);
  const div = useMemo(() => createDivergingScale({ baseline: 0, halfDomain: 10 }), []);
  const cat = useMemo(() => createCategoricalScale(), []);
  return (
    <Section id="sec-scales" title="Shared scales board">
      <div className="viz-pg-stack viz-pg-wrap">
        <div className="viz-pg-fixture" data-testid="scale-sequential">
          <h3 className="viz-pg-h3">Sequential (0 to 100)</h3>
          <ScaleLegend entries={seq.legend()} label="Sequential legend" />
          <ul className="viz-pg-samples">
            {SEQUENTIAL_SAMPLES.map((v, i) => {
              const s = seq.style(v);
              return <li key={i}>{v === null ? 'Missing (—)' : `${v}: ${s.kind === 'unshaded' ? 'not shaded' : `step ${s.step}`}`}</li>;
            })}
          </ul>
        </div>
        <div className="viz-pg-fixture" data-testid="scale-diverging">
          <h3 className="viz-pg-h3">Diverging (baseline 0, plus or minus 10 pts)</h3>
          <ScaleLegend entries={div.legend()} label="Diverging legend" />
          <ul className="viz-pg-samples">
            {DIVERGING_SAMPLES.map((v, i) => {
              const s = div.style(v);
              return (
                <li key={i} data-testid="diverging-sample">
                  <span
                    className="viz-pg-scale-swatch"
                    style={s.cssVar ? { backgroundColor: `var(--viz-${s.cssVar})` } : undefined}
                    aria-hidden="true"
                  />{' '}
                  {divergingText(s)}
                </li>
              );
            })}
          </ul>
        </div>
        <div className="viz-pg-fixture" data-testid="scale-categorical">
          <h3 className="viz-pg-h3">Categorical</h3>
          <ScaleLegend entries={cat.legend()} label="Categorical legend" />
          <ul className="viz-pg-samples">
            {CATEGORY_SAMPLES.map((id, i) => <li key={i}>{id === null ? 'Missing (—)' : cat.style(id).label}</li>)}
          </ul>
        </div>
        <div className="viz-pg-fixture" data-testid="scale-missing">
          <h3 className="viz-pg-h3">Missing versus low</h3>
          <Legend
            surface="basketball"
            entries={[
              { kind: 'band', step: 1, label: 'Lowest band: a small value' },
              { kind: 'missing', label: 'Missing (—): no value, not a small value' },
              { kind: 'dashed', label: `Italic or dashed: fewer than ${NBA_SMALL_SAMPLE} shots.` },
            ]}
          />
        </div>
      </div>
    </Section>
  );
}

export function AdvancedPlotSections() {
  return (
    <>
      <HexbinSection />
      <HexComparisonSection />
      <DensitySection />
      <ScalesSection />
    </>
  );
}
