// Scene registry demo for /dev/viz: valid specs for every type (density via the dev registry) and each error mode.
import { useMemo, type ReactNode } from 'react';
import { BasketballCourt, hexbin, annotateHexZones, renderScene, validateSceneSpec, PRODUCTION_LAYER_TYPES } from '../../viz';
import type { SceneSpec } from '../../viz';
import { DEV_RENDERERS, DEV_VALIDATORS, DEV_REGISTRY_MARKER } from './devSceneRegistry';
import { Section } from './Section';

const CTX = {
  highlightKey: null,
  activeKey: null,
  labelUnits: { name: 1.2, value: 1.5, halo: 0.4 },
  renderLegend: (variant: string) => <p className="viz-pg-note">Legend ({variant})</p>,
};

const PTS = Array.from({ length: 40 }, (_, i) => ({ x: ((i * 7) % 21) - 10, y: 6 + ((i * 5) % 22), made: i % 3 === 0 }));
const BINS = annotateHexZones(hexbin(PTS).bins, new Map());

const SPECS: { label: string; spec: SceneSpec | Record<string, unknown> }[] = [
  {
    label: 'Zones',
    spec: {
      surface: 'basketball',
      layers: [{
        type: 'zone',
        cells: [{
          id: 'demo', d: 'M-8 0 H8 V19 H-8 Z', tone: 'above', opacity: 0.4,
          label: { x: 0, y: 10, anchor: 'middle', lines: [{ kind: 'name', text: 'Paint' }] },
        }],
      }],
    },
  },
  { label: 'Points', spec: { surface: 'basketball', layers: [{ type: 'points', primary: PTS.filter((p) => p.made), secondary: PTS.filter((p) => !p.made) }] } },
  { label: 'Hex', spec: { surface: 'basketball', layers: [{ type: 'hex', bins: BINS, nmax: Math.max(1, ...BINS.map((b) => b.fga)), minSample: 2 }] } },
  { label: 'Annotation', spec: { surface: 'basketball', layers: [{ type: 'annotation', x: 0, y: 25, text: 'Annotation text node' }] } },
  { label: 'Density (dev registry only)', spec: { surface: 'basketball', layers: [{ type: 'density', points: PTS, bandwidth: 3 }] } },
];

const ERRORS: { label: string; spec: unknown; dev?: boolean }[] = [
  { label: 'Unknown surface', spec: { surface: 'hockey', layers: [] } },
  { label: 'Unknown type', spec: { surface: 'basketball', layers: [{ type: 'heatmap' }] } },
  { label: 'Density in production', spec: { surface: 'basketball', layers: [{ type: 'density', points: [], bandwidth: 3 }] } },
  { label: 'Bad config', spec: { surface: 'basketball', layers: [{ type: 'annotation', x: 'left', y: 1, text: 'x' }] } },
];

function caught(spec: unknown, dev: boolean): string {
  try {
    validateSceneSpec(spec, dev ? DEV_VALIDATORS : undefined);
    return 'No error';
  } catch (e) {
    return e instanceof Error ? e.message : String(e);
  }
}

function Rendered({ spec }: { spec: unknown }): ReactNode {
  const slots = useMemo(() => renderScene(validateSceneSpec(spec, DEV_VALIDATORS), CTX, DEV_RENDERERS), [spec]);
  return (
    <>
      <BasketballCourt title="Scene registry example" description="Synthetic scene built from a spec" underlay={slots.underlay}>{slots.content}</BasketballCourt>
      {slots.external}
    </>
  );
}

export function SceneRegistrySection() {
  return (
    <Section id="sec-scene-registry" title="Scene registry">
      <p className="viz-pg-note">{DEV_REGISTRY_MARKER}. Production types: {PRODUCTION_LAYER_TYPES.join(', ')}.</p>
      <div className="viz-pg-stack">
        {SPECS.map((s) => (
          <figure key={s.label} className="viz-pg-fixture" data-testid="registry-valid">
            <figcaption>{s.label}</figcaption>
            <Rendered spec={s.spec} />
          </figure>
        ))}
      </div>
      <ul className="viz-pg-errors">
        {ERRORS.map((e) => (
          <li key={e.label} data-testid="registry-error"><strong>{e.label}:</strong> <code>{caught(e.spec, false)}</code></li>
        ))}
      </ul>
    </Section>
  );
}
