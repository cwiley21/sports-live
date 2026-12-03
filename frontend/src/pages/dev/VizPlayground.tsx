// Dev-only playground for the viz engine. Registered in App.tsx only when import.meta.env.DEV.
// Everything here is a synthetic fixture; no hooks from src/hooks, nothing is fetched.
import { useMemo, useRef, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  Annotation, Arrow, BaseballDiamond, BasketballCourt, DIAMOND_BOUNDS, DIAMOND_VIEWBOX, FootballField, LayerStack,
  Legend, Marker, NFL_DEPTH_FIXTURE, Path, Polygon, ScatterPlot, STRIKEZONE_BOUNDS, STRIKEZONE_VIEWBOX, StrikeZone,
  ZoneFills, ZoneLabels, nbaShotsToZoneStats, nbaZoneShape, nflDepthBandStats, prepareNbaShots, prepareScatter,
  unitsForPx, useMeasuredWidth, COVERAGE_SHELL_KEYS, COVERAGE_SHELL_LABELS,
  type MarkersLayer, type ZoneCell, type Scene, type VectorsLayer, type ZonesLayer, type FieldViewport,
} from '../../viz';
import { PassRushSplit } from '../../components/analytics/passRush/PassRushSplit';
import { buildPassRushView } from '../../components/analytics/passRush/passRushModel';
import {
  fixtureEmpty, fixturePreFtn, fixtureReady, fixtureSmallSample, fixtureUnavailable,
  fixtureUnavailablePast, passRushFixtureFor,
} from '../../dev-fixtures/passRushFixtures';
import { CoverageBlock } from '../../components/analytics/fieldViews/CoverageBlock';
import { buildCoverageView } from '../../components/analytics/passRush/coverageModel';
import { coverageFixtureAllShells } from '../../dev-fixtures/coverageFixtures';
import { DriveChart } from '../../components/game/DriveChart';
import { ThrowZoneGrid } from '../../components/analytics/fieldViews/ThrowZoneGrid';
import { RunGapArrows } from '../../components/analytics/fieldViews/RunGapArrows';
import { RouteTree } from '../../components/analytics/fieldViews/RouteTree';
import { hashNote, runGapView, throwZoneView } from '../../components/analytics/fieldViews/fieldViewModel';
import {
  driveFixtureFor, liveDriveFixture, routeFixtureFor, runGapFixtureFor, throwZoneFixtureFor,
  type FixtureState,
} from '../../dev-fixtures/fieldViewFixtures';
import {
  SAMPLE_KINDS, makePrimitiveSample, makeSample, type SampleKind,
} from '../../dev-fixtures/vizFixtures';
import {
  CONTRAST_BOARD, makeCourtZonesFixture, makeDiamondMarkers, makePitches, makeShotPoints,
} from '../../dev-fixtures/crossSportFixtures';
import { contrastRatio } from '../../viz/core/contrast';
import { NbaShotChart } from '../../components/nba/NbaShotChart';
import { formatDelta, formatValue } from '../../components/analytics/axFormat';
import { nbaSampleLine } from '../../components/nba/nbaFormat';
import { Section } from './Section';
import { AdvancedPlotSections } from './AdvancedPlotSections';
import { BenchmarkSection } from './BenchmarkSection';
import { SceneRegistrySection } from './SceneRegistrySection';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsSections.css';
import '../../styles/VizPlayground.css';

const LAYERS = ['zone', 'path', 'vector', 'marker', 'annotation'] as const;
type Layer = (typeof LAYERS)[number];
const WIDTHS = [
  { label: '360px', css: '360px' },
  { label: '1024px', css: '1024px' },
  { label: 'Fit', css: '100%' },
] as const;
type PrState = 'sample' | 'ready' | 'small' | 'preFtn' | 'empty' | 'unavailable' | 'unavailablePast';
const PR_STATES: { key: PrState; label: string }[] = [
  { key: 'sample', label: 'Follow sample' },
  { key: 'ready', label: 'Ready' },
  { key: 'small', label: 'Small sample' },
  { key: 'preFtn', label: 'Pre-FTN' },
  { key: 'empty', label: 'Empty' },
  { key: 'unavailable', label: 'Unavailable (current)' },
  { key: 'unavailablePast', label: 'Unavailable (past)' },
];

const LOCAL: FieldViewport = { kind: 'local', losY: 60, aheadYd: 20, behindYd: 8 };
/** The full field is shown landscape and capped in width so it does not fill the page (about 640 x 285 px). */
const FULL_FIELD_MAX_WIDTH_PX = 640;
const FULL: FieldViewport = { kind: 'full' };
const label = (k: string) => k.charAt(0).toUpperCase() + k.slice(1);

function sceneLayers(scene: Scene) {
  return {
    markers: scene.layers.find((l): l is MarkersLayer => l.type === 'markers'),
    vectors: scene.layers.find((l): l is VectorsLayer => l.type === 'vectors'),
    zones: scene.layers.find((l): l is ZonesLayer => l.type === 'zones'),
  };
}

function FieldSection({ id, title, viewport, kind }: { id: string; title: string; viewport: FieldViewport; kind: SampleKind }) {
  const scene = makeSample(kind);
  const { markers } = sceneLayers(scene);
  return (
    <Section id={id} title={title} empty={!markers}>
      <div style={viewport.kind === 'full' ? { maxWidth: FULL_FIELD_MAX_WIDTH_PX, width: '100%' } : undefined}>
        <FootballField
          title={title}
          description={scene.description}
          viewport={viewport}
          orientation={viewport.kind === 'full' ? 'landscape' : 'portrait'}
          losY={viewport.kind === 'local' ? 60 : undefined}
        >
          <LayerStack>
            {(markers?.items ?? []).map((m) => (
              <Marker key={m.id} x={m.at.x} y={m.at.y} r={viewport.kind === 'full' ? 7 : 5} shape={m.shape} />
            ))}
          </LayerStack>
        </FootballField>
      </div>
    </Section>
  );
}

const ZONES_FIXTURE = makeCourtZonesFixture();
const SPARSE_SHOTS = makeShotPoints('sparse');
const DENSE_SHOTS = makeShotPoints('dense');
const PITCH_KINDS = ['empty', 'sparse', 'dense'] as const;
const NFL_EMPTY_BAND_NOTE = 'The 20+ band is left empty in this fixture to show a missing rate.';

/** Label size in viewBox units so the text renders at 11 CSS px whatever the measured width. */
const fixedLabelSize = (viewBoxWidth: number, renderedPx: number) => 11 * viewBoxWidth / Math.max(renderedPx, 1);

function ShotZonesSection() {
  const [highlight, setHighlight] = useState<string | null>(null);
  const choices = ZONES_FIXTURE.filter((z) => z.fga >= 1);
  return (
    <Section id="sec-shot-zones" title="Shot chart, zones view">
      <div className="viz-pg-group" role="group" aria-label="Highlight zone">
        <button type="button" className="viz-pg-btn" aria-pressed={highlight === null} onClick={() => setHighlight(null)}>None</button>
        {choices.map((z) => (
          <button key={z.zone} type="button" className="viz-pg-btn" aria-pressed={highlight === z.zone} onClick={() => setHighlight(z.zone)}>
            {z.zone}
          </button>
        ))}
      </div>
      <div className="viz-pg-stack">
        <div className="viz-pg-fixture">
          <NbaShotChart zones={ZONES_FIXTURE} view="zones" highlightKey={highlight} onHighlight={setHighlight} name="Synthetic player" season="2099-00" />
        </div>
        <div className="viz-pg-fixture ax-table-wrap">
          <table className="ax-table axn-zones__table">
            <caption className="ax-sr-only">Synthetic shooting by zone</caption>
            <thead>
              <tr>
                <th scope="col">Zone</th><th scope="col">FG%</th><th scope="col">League</th>
                <th scope="col">vs league</th><th scope="col">Shots</th>
              </tr>
            </thead>
            <tbody>
              {ZONES_FIXTURE.map((z) => (
                <tr
                  key={z.zone}
                  tabIndex={0}
                  className={highlight === z.zone ? 'is-highlighted' : undefined}
                  onMouseEnter={() => setHighlight(z.zone)}
                  onMouseLeave={() => setHighlight(null)}
                  onFocus={() => setHighlight(z.zone)}
                  onBlur={() => setHighlight(null)}
                >
                  <th scope="row">{z.zone}</th>
                  <td className="ax-td--value">{formatValue(z.pct, 'rate')}</td>
                  <td>{formatValue(z.league_pct, 'rate')}</td>
                  <td>{formatDelta(z.delta, 'rate')}</td>
                  <td>{nbaSampleLine(z.fga, 'shots')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Section>
  );
}

function SharedPlotsSection() {
  const wrapRef = useRef<HTMLDivElement>(null);
  const widthPx = useMeasuredWidth(wrapRef);
  const units = { name: unitsForPx(11, 52, widthPx), value: unitsForPx(13, 52, widthPx), halo: unitsForPx(3, 52, widthPx) };
  const stats = useMemo(() => nbaShotsToZoneStats(SPARSE_SHOTS), []);
  const prepared = useMemo(() => prepareNbaShots(SPARSE_SHOTS), []);
  const cells = useMemo<ZoneCell[]>(() => {
    const out: ZoneCell[] = [];
    for (const st of stats) {
      const shape = nbaZoneShape(st.id);
      if (!shape || st.rate === null) continue;
      out.push({
        id: st.id, d: shape.d, evenOdd: shape.evenOdd,
        tone: st.rate >= 0.4 ? 'above' : 'below', opacity: 0.4,
        label: {
          x: shape.label.x, y: shape.label.y, anchor: shape.label.anchor, leader: shape.label.leader,
          lines: [
            ...shape.label.nameLines.map((text) => ({ kind: 'name' as const, text })),
            { kind: 'value' as const, text: formatValue(st.rate, 'rate') },
          ],
        },
      });
    }
    return out;
  }, [stats]);
  const nfl = useMemo(() => nflDepthBandStats(NFL_DEPTH_FIXTURE.filter((t) => t.airYards < 20)), []);
  const title = 'Shared plots on the court, zones from 12 synthetic shots';
  return (
    <Section id="sec-shared-plots" title="Shared plots">
      <div className="viz-pg-stack">
        <div className="viz-pg-fixture" ref={wrapRef}>
          <BasketballCourt title={title} description={title} underlay={<ZoneFills cells={cells} />}>
            <ZoneLabels cells={cells} labelUnits={units} />
            <ScatterPlot primary={prepared.makes} secondary={prepared.misses} />
          </BasketballCourt>
        </div>
        <div className="viz-pg-fixture ax-table-wrap">
          <table className="ax-table" data-testid="nfl-depth-table">
            <caption>NFL depth bands (synthetic throws). {NFL_EMPTY_BAND_NOTE}</caption>
            <thead>
              <tr><th scope="col">Band (air yards)</th><th scope="col">n</th><th scope="col">Completion rate</th></tr>
            </thead>
            <tbody>
              {nfl.map((b) => (
                <tr key={b.id}>
                  <th scope="row">{b.id}</th>
                  <td>{b.sampleSize}</td>
                  <td>{b.rate === null ? '—' : formatValue(b.rate, 'rate')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Section>
  );
}

function StrikeZoneSection() {
  const [kind, setKind] = useState<(typeof PITCH_KINDS)[number]>('sparse');
  const ref = useRef<HTMLDivElement>(null);
  const widthPx = useMeasuredWidth(ref);
  const { kept } = prepareScatter(makePitches(kind), STRIKEZONE_BOUNDS);
  const inside = kept.filter((p) => p.inZone);
  const outside = kept.filter((p) => !p.inZone);
  return (
    <Section id="sec-strikezone" title="Strike zone (Illustrative)">
      <div className="viz-pg-group" role="group" aria-label="Pitch sample">
        {PITCH_KINDS.map((k) => (
          <button key={k} type="button" className="viz-pg-btn" aria-pressed={kind === k} onClick={() => setKind(k)}>{label(k)}</button>
        ))}
      </div>
      <div className="viz-pg-fixture viz-pg-fixture--sz" ref={ref}>
        <StrikeZone labelSize={fixedLabelSize(STRIKEZONE_VIEWBOX.width, widthPx)}>
          <ScatterPlot primary={inside} secondary={outside} radius={0.06} ring={0.015} crossSize={0.11} />
        </StrikeZone>
      </div>
      <Legend surface="strike-zone" entries={[{ label: 'In zone', shape: 'circle' }, { label: 'Outside zone', shape: 'cross' }]} />
    </Section>
  );
}

function DiamondSection() {
  const [withMarkers, setWithMarkers] = useState(true);
  const ref = useRef<HTMLDivElement>(null);
  const widthPx = useMeasuredWidth(ref);
  const { kept } = prepareScatter(withMarkers ? makeDiamondMarkers() : [], DIAMOND_BOUNDS);
  return (
    <Section id="sec-diamond" title="Baseball diamond (Illustrative)">
      <div className="viz-pg-group" role="group" aria-label="Diamond sample">
        <button type="button" className="viz-pg-btn" aria-pressed={!withMarkers} onClick={() => setWithMarkers(false)}>Empty</button>
        <button type="button" className="viz-pg-btn" aria-pressed={withMarkers} onClick={() => setWithMarkers(true)}>6 markers</button>
      </div>
      <div className="viz-pg-fixture viz-pg-fixture--diamond" ref={ref}>
        <BaseballDiamond labelSize={fixedLabelSize(DIAMOND_VIEWBOX.width, widthPx)}>
          <ScatterPlot primary={kept} secondary={[]} radius={2} ring={0.5} />
        </BaseballDiamond>
      </div>
      <Legend surface="baseball" entries={[{ label: 'Marker', shape: 'circle' }]} />
    </Section>
  );
}

function ContrastSection() {
  return (
    <Section id="sec-contrast" title="Contrast board">
      <div className="ax-table-wrap">
        <table className="ax-table">
          <caption className="ax-sr-only">Measured contrast ratios</caption>
          <thead>
            <tr><th scope="col">Pairing</th><th scope="col">Foreground</th><th scope="col">Background</th><th scope="col">Ratio</th><th scope="col">Result</th></tr>
          </thead>
          <tbody>
            {CONTRAST_BOARD.map((r) => {
              const ratio = contrastRatio(r.fg.hex, r.bg.hex);
              const need = r.role === 'text' ? 4.5 : 3;
              return (
                <tr key={r.label}>
                  <th scope="row">{r.label}</th>
                  <td><span className="viz-pg-swatch" style={{ background: r.fg.hex }} aria-hidden="true" /> {r.fg.token} {r.fg.hex}</td>
                  <td><span className="viz-pg-swatch" style={{ background: r.bg.hex }} aria-hidden="true" /> {r.bg.token} {r.bg.hex}</td>
                  <td>{ratio.toFixed(2)}</td>
                  <td>{ratio >= need ? 'Pass' : 'Fail'} ({r.role === 'text' ? 'text 4.5' : 'marks 3'})</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Section>
  );
}

const FV_STATES: { key: FixtureState; label: string }[] = [
  { key: 'empty', label: 'Empty' },
  { key: 'sparse', label: 'Sparse' },
  { key: 'dense', label: 'Dense' },
];

function StateButtons<T extends string>({ label: aria, options, value, onPick }: {
  label: string; options: { key: T; label: string }[]; value: T; onPick: (k: T) => void;
}) {
  return (
    <div className="viz-pg-group" role="group" aria-label={aria}>
      {options.map((o) => (
        <button key={o.key} type="button" className="viz-pg-btn" aria-pressed={value === o.key} onClick={() => onPick(o.key)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

type DriveVariant = FixtureState | 'live' | 'oppTd';
const DRIVE_OPTIONS: { key: DriveVariant; label: string }[] = [
  ...FV_STATES, { key: 'live', label: 'Live (unverified)' }, { key: 'oppTd', label: 'Opp touchdown' },
];

function driveFixtureForVariant(v: DriveVariant) {
  if (v === 'live') return liveDriveFixture();
  if (v === 'oppTd') {
    const d = driveFixtureFor('dense');
    return { ...d, drives: d.drives.filter((x) => x.result === 'Opp touchdown' || x.result === 'Touchdown') };
  }
  return driveFixtureFor(v);
}

// DriveChart reads from a hook, so a local client is seeded with the fixtures and never fetches.
function makeDriveClient() {
  const qc = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: Infinity, refetchOnMount: false, refetchOnWindowFocus: false, refetchOnReconnect: false },
    },
  });
  for (const o of DRIVE_OPTIONS) qc.setQueryData(['nfl-analytics', 'drives', `pg-${o.key}`], driveFixtureForVariant(o.key));
  return qc;
}

function FieldDrivesSection() {
  const [variant, setVariant] = useState<DriveVariant>('dense');
  const [qc] = useState(makeDriveClient);
  return (
    <Section id="sec-field-drives" title="Drive chart">
      <StateButtons label="Drive chart state" options={DRIVE_OPTIONS} value={variant} onPick={setVariant} />
      <div className="viz-pg-fixture">
        <QueryClientProvider client={qc}>
          <DriveChart gameId={`pg-${variant}`} isLive={false} awayAbbr="BUF" homeAbbr="KC" scoreLine="BUF 17, KC 24" />
        </QueryClientProvider>
      </div>
    </Section>
  );
}

function FieldZonesSection() {
  const [state, setState] = useState<FixtureState>('dense');
  const view = useMemo(() => throwZoneView(throwZoneFixtureFor(state)), [state]);
  return (
    <Section id="sec-field-zones" title="Throw zones">
      <StateButtons label="Throw zone state" options={FV_STATES} value={state} onPick={setState} />
      <div className="viz-pg-fixture">
        <ThrowZoneGrid view={view} subjectName="KC" season={2025} />
      </div>
    </Section>
  );
}

type GapVariant = FixtureState | 'charted' | 'uncharted';
const GAP_OPTIONS: { key: GapVariant; label: string }[] = [
  ...FV_STATES, { key: 'charted', label: 'Charted (hash L, box avg)' }, { key: 'uncharted', label: 'Not charted' },
];

function FieldGapsSection() {
  const [variant, setVariant] = useState<GapVariant>('dense');
  const resp = useMemo(
    () => (variant === 'charted' ? runGapFixtureFor('dense', true) : variant === 'uncharted' ? runGapFixtureFor('dense', false) : runGapFixtureFor(variant)),
    [variant],
  );
  const view = useMemo(() => runGapView(resp), [resp]);
  return (
    <Section id="sec-field-gaps" title="Run gaps">
      <StateButtons label="Run gap state" options={GAP_OPTIONS} value={variant} onPick={setVariant} />
      <div className="viz-pg-fixture">
        <RunGapArrows view={view} hashNote={hashNote(resp.charting)} subjectName="KC" season={2025} />
      </div>
    </Section>
  );
}

function FieldRoutesSection() {
  const [state, setState] = useState<FixtureState>('dense');
  const resp = useMemo(() => routeFixtureFor(state), [state]);
  return (
    <Section id="sec-field-routes" title="Route tree">
      <StateButtons label="Route tree state" options={FV_STATES} value={state} onPick={setState} />
      <div className="viz-pg-fixture">
        <RouteTree view={resp} subjectName="Synthetic WR" season={2025} />
      </div>
    </Section>
  );
}

const PROVISIONAL_SHELLS: readonly string[] = ['cover-6', 'cover-9', '2-man'];

function CoverageShellsSection() {
  const [state, setState] = useState<FixtureState>('dense');
  const resp = useMemo(() => coverageFixtureAllShells(state), [state]);
  return (
    <Section id="sec-coverage-shells" title="Coverage shells">
      <p>Development only. Synthetic fixture.</p>
      <StateButtons label="Coverage shells state" options={FV_STATES} value={state} onPick={setState} />
      {COVERAGE_SHELL_KEYS.map((key) => (
        <div key={key} className="viz-pg-fixture" data-testid={`cov-shell-${key}`}>
          <h3>
            {COVERAGE_SHELL_LABELS[key]}
            {PROVISIONAL_SHELLS.includes(key) ? ' (provisional (owner review))' : ''}
          </h3>
          <CoverageBlock view={buildCoverageView(resp, key, { subjectLabel: 'Fixture' })} coverageKey={key} />
        </div>
      ))}
    </Section>
  );
}

export function VizPlayground() {
  const [kind, setKind] = useState<SampleKind>('sparse');
  const [width, setWidth] = useState<(typeof WIDTHS)[number]>(WIDTHS[2]);
  const [hidden, setHidden] = useState<Set<Layer>>(new Set());
  const [prState, setPrState] = useState<PrState>('sample');

  const prn = makePrimitiveSample(kind);
  const stack = sceneLayers(makeSample(kind));

  const prResp =
    prState === 'sample' ? passRushFixtureFor(kind)
    : prState === 'ready' ? fixtureReady
    : prState === 'small' ? fixtureSmallSample
    : prState === 'preFtn' ? fixturePreFtn
    : prState === 'empty' ? fixtureEmpty
    : prState === 'unavailable' ? fixtureUnavailable
    : fixtureUnavailablePast;
  const prView = buildPassRushView(prResp, { subjectLabel: 'KC', kind: 'defense' });

  const toggle = (l: Layer) =>
    setHidden((prev) => {
      const next = new Set(prev);
      if (next.has(l)) next.delete(l);
      else next.add(l);
      return next;
    });

  const hideClasses = LAYERS.filter((l) => hidden.has(l)).map((l) => `viz-pg-hide-${l}`).join(' ');

  return (
    <div className="viz-pg">
      <header>
        <h1>Development only. Synthetic fixture.</h1>
        <p>
          Every number and shape on this page is made up to exercise the viz engine. The stacking breakpoint is a
          viewport media query, so the width presets only narrow the frame: also resize the browser window or use
          device mode to check the real 360px and 1024px layouts.
        </p>
      </header>

      <div className="viz-pg-controls">
        <fieldset className="viz-pg-group">
          <legend>Sample</legend>
          {SAMPLE_KINDS.map((k) => (
            <button key={k} type="button" className="viz-pg-btn" aria-pressed={kind === k} onClick={() => setKind(k)}>
              {label(k)}
            </button>
          ))}
        </fieldset>
        <fieldset className="viz-pg-group">
          <legend>Width</legend>
          {WIDTHS.map((w) => (
            <button key={w.label} type="button" className="viz-pg-btn" aria-pressed={width.label === w.label} onClick={() => setWidth(w)}>
              {w.label}
            </button>
          ))}
        </fieldset>
        <fieldset className="viz-pg-group">
          <legend>Layers</legend>
          {LAYERS.map((l) => (
            <label key={l}>
              <input type="checkbox" checked={!hidden.has(l)} onChange={() => toggle(l)} /> {l}
            </label>
          ))}
        </fieldset>
      </div>

      <div className="viz-pg-frame">
        <div data-testid="pg-frame" className={hideClasses} style={{ width: width.css }}>
          <FieldSection id="sec-field-full" title="Football field (full)" viewport={FULL} kind={kind} />
          <FieldSection id="sec-field-local" title="Football field (local viewport)" viewport={LOCAL} kind={kind} />

          <Section id="sec-markers" title="Markers and arrows" empty={prn.markers.length + prn.arrows.length === 0}>
            <FootballField title="Markers and arrows" description="Synthetic markers and arrows" viewport={LOCAL} losY={60}>
              <LayerStack>
                {prn.markers.map((m, i) => <Marker key={`m${i}`} x={m.at.x} y={m.at.y} r={6} shape={m.shape} />)}
                {prn.arrows.map((a, i) => <Arrow key={`a${i}`} from={a.from} to={a.to} trimEnd={2} />)}
              </LayerStack>
            </FootballField>
          </Section>

          <Section id="sec-paths" title="Paths and polygons" empty={prn.paths.length + prn.polygons.length === 0}>
            <FootballField title="Paths and polygons" description="Synthetic paths and polygons" viewport={LOCAL} losY={60}>
              <LayerStack>
                {prn.polygons.map((p, i) => <Polygon key={`p${i}`} points={p} tone="secondary" />)}
                {prn.paths.map((p, i) => <Path key={`l${i}`} points={p} dashed={i % 2 === 1} />)}
              </LayerStack>
            </FootballField>
          </Section>

          <Section id="sec-annotation" title="Annotation and legend" empty={prn.annotations.length + prn.legend.length === 0}>
            <FootballField title="Annotation and legend" description="Synthetic annotations" viewport={LOCAL} losY={60}>
              <LayerStack>
                {prn.annotations.map((a, i) => <Annotation key={`n${i}`} x={a.at.x} y={a.at.y} text={a.text} />)}
              </LayerStack>
            </FootballField>
            <Legend entries={prn.legend} />
          </Section>

          <Section id="sec-stack" title="Layer stack" empty={!stack.markers && !stack.vectors && !stack.zones}>
            <FootballField title="Layer stack" description="Synthetic layered scene" viewport={LOCAL} losY={60}>
              <LayerStack>
                {(stack.markers?.items ?? []).map((m) => <Marker key={m.id} x={m.at.x} y={m.at.y} r={4} shape={m.shape} />)}
                {(stack.vectors?.items ?? []).map((v) => <Arrow key={v.id} from={v.from} to={v.to} trimEnd={1} tone="muted" />)}
                {(stack.zones?.items ?? []).map((z) => <Polygon key={z.id} points={z.polygon} tone="secondary" />)}
              </LayerStack>
            </FootballField>
          </Section>

          <Section id="sec-passrush" title="Pass-rush comparison">
            <div className="viz-pg-group" role="group" aria-label="Pass-rush state">
              {PR_STATES.map((s) => (
                <button key={s.key} type="button" className="viz-pg-btn" aria-pressed={prState === s.key} onClick={() => setPrState(s.key)}>
                  {s.label}
                </button>
              ))}
            </div>
            <PassRushSplit view={prView} />
          </Section>

          <FieldDrivesSection />
          <FieldZonesSection />
          <FieldGapsSection />
          <FieldRoutesSection />
          <CoverageShellsSection />

          <Section id="sec-court-empty"title="Basketball court (empty)">
            <div className="viz-pg-fixture">
              <BasketballCourt title="Empty basketball half-court" description="Synthetic fixture: court lines only, no marks" />
            </div>
          </Section>

          <ShotZonesSection />

          <Section id="sec-shot-points" title="Shot chart, points view">
            <div className="viz-pg-stack">
              <div className="viz-pg-fixture">
                <NbaShotChart zones={ZONES_FIXTURE} points={SPARSE_SHOTS} view="points" name="Synthetic sparse sample" season="2099-00" />
              </div>
              <div className="viz-pg-fixture">
                <NbaShotChart zones={ZONES_FIXTURE} points={DENSE_SHOTS} view="points" name="Synthetic dense sample" season="2099-00" />
              </div>
            </div>
          </Section>

          <SharedPlotsSection />
          <StrikeZoneSection />
          <DiamondSection />
          <ContrastSection />
          <AdvancedPlotSections />
          <SceneRegistrySection />
          <BenchmarkSection />
        </div>
      </div>
    </div>
  );
}

export default VizPlayground;
