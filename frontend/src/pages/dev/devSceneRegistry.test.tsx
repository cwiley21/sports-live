import { describe, it, expect, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import { BasketballCourt, PRODUCTION_RENDERERS, SceneSpecError, renderScene, validateSceneSpec } from '../../viz';
import { DEV_RENDERERS, DEV_VALIDATORS } from './devSceneRegistry';

afterEach(cleanup);

const pts = Array.from({ length: 30 }, (_, i) => ({ x: (i % 6) - 3, y: 8 + (i % 5) }));
const spec = { surface: 'basketball', layers: [{ type: 'density', points: pts, bandwidth: 3 }] };
const ctx = { highlightKey: null, activeKey: null, labelUnits: { name: 11, value: 13, halo: 3 }, renderLegend: () => null };

describe('dev scene registry', () => {
  it('adds only density to the production renderers', () => {
    expect(Object.keys(DEV_RENDERERS).sort()).toEqual([...Object.keys(PRODUCTION_RENDERERS), 'density'].sort());
  });
  it('production validation rejects density, the dev validator accepts it', () => {
    expect(() => validateSceneSpec(spec)).toThrow(SceneSpecError);
    expect(() => validateSceneSpec(spec, DEV_VALIDATORS)).not.toThrow();
  });
  it('rejects a bad bandwidth', () => {
    const bad = { surface: 'basketball', layers: [{ type: 'density', points: pts, bandwidth: 0 }] };
    expect(() => validateSceneSpec(bad, DEV_VALIDATORS)).toThrow(/bandwidth/);
  });
  it('renders a DensityPlot through the dev registry', () => {
    const s = renderScene(validateSceneSpec(spec, DEV_VALIDATORS), ctx, DEV_RENDERERS);
    const { container } = render(<BasketballCourt title="t" description="d" underlay={s.underlay}>{s.content}</BasketballCourt>);
    expect(container.querySelector('.viz-density')).not.toBeNull();
  });
});
