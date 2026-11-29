// Dev-only playground for the viz engine. Registered in App.tsx only when import.meta.env.DEV.
// Everything here is a synthetic fixture; no hooks from src/hooks, nothing is fetched.
import { useState, type ReactNode } from 'react';
import {
  Annotation, Arrow, FootballField, LayerStack, Legend, Marker, Path, Polygon,
  type MarkersLayer, type Scene, type VectorsLayer, type ZonesLayer, type FieldViewport,
} from '../../viz';
import { PassRushSplit } from '../../components/analytics/passRush/PassRushSplit';
import { buildPassRushView } from '../../components/analytics/passRush/passRushModel';
import {
  fixtureEmpty, fixturePreFtn, fixtureReady, fixtureSmallSample, fixtureUnavailable,
  fixtureUnavailablePast, passRushFixtureFor,
} from '../../dev-fixtures/passRushFixtures';
import {
  SAMPLE_KINDS, makePrimitiveSample, makeSample, type SampleKind,
} from '../../dev-fixtures/vizFixtures';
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

function Section({ id, title, empty, children }: { id: string; title: string; empty?: boolean; children: ReactNode }) {
  return (
    <section className="viz-pg-section" data-testid={id} aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>{title} <span className="viz-badge">Synthetic fixture</span></h2>
      {empty ? <p className="viz-pg-empty">No items</p> : null}
      {children}
    </section>
  );
}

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
        </div>
      </div>
    </div>
  );
}

export default VizPlayground;
