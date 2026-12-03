// Dev-only scene registry: the production renderers plus density. This file is the ONLY importer of
// DensityPlot outside viz/plots, and only pages/dev may import this file (guarded by devOnlyImports.test.ts).
import { SceneSpecError, PRODUCTION_RENDERERS, type ExtraLayerValidators, type LayerRendererMap, type LayerSpec } from '../../viz';
import { DensityPlot } from '../../viz/plots/DensityPlot';
import type { DensityPoint } from '../../viz/plots/density';

/** A human-readable literal that survives minification; check:demo asserts it is absent from production. */
export const DEV_REGISTRY_MARKER = 'Dev scene registry with density layer';

export interface DensityLayerSpec {
  type: 'density';
  points: DensityPoint[];
  bandwidth: number;
}

const isRec = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const finite = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

/** Passed to validateSceneSpec as an extra validator; production validation has no density type. */
export const DEV_VALIDATORS: ExtraLayerValidators = {
  density: { keys: ['type', 'points', 'bandwidth'], validate: (layer, layerIndex) => {
    const fail = (field: string, problem: string): never => {
      throw new SceneSpecError(`layer ${layerIndex} (type "density"): field "${field}" ${problem}`, { layerIndex, type: 'density', field, allowed: null });
    };
    const pts = layer.points;
    if (!Array.isArray(pts)) return fail('points', 'must be an array');
    pts.forEach((p, i) => {
      if (!isRec(p) || !finite(p.x) || !finite(p.y)) fail(`points[${i}]`, 'must have finite x and y');
    });
    if (!finite(layer.bandwidth) || layer.bandwidth <= 0) fail('bandwidth', 'must be a finite number greater than 0');
  } },
};

export const DEV_RENDERERS: LayerRendererMap<LayerSpec | DensityLayerSpec> = {
  ...PRODUCTION_RENDERERS,
  density: (layer) => ({ underlay: <DensityPlot points={layer.points} /> }),
};
