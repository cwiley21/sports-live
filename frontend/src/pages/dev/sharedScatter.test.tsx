import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import * as scatter from '../../viz/plots/scatter';

vi.mock('../../viz/plots/scatter', async (importOriginal) => {
  const orig = await importOriginal<typeof import('../../viz/plots/scatter')>();
  return { ...orig, prepareScatter: vi.fn(orig.prepareScatter) };
});

import { NbaShotChart } from '../../components/nba/NbaShotChart';
import { DIAMOND_BOUNDS, STRIKEZONE_BOUNDS } from '../../viz';
import { makeCourtZonesFixture, makeShotPoints } from '../../dev-fixtures/crossSportFixtures';
import { VizPlayground } from './VizPlayground';

const spy = vi.mocked(scatter.prepareScatter);
beforeEach(() => { spy.mockClear(); });
afterEach(cleanup);

const calledWith = (bounds: unknown) => spy.mock.calls.some((c) => c[1] === bounds);

describe('shared scatter', () => {
  it('NBA chart uses prepareScatter', () => {
    render(<NbaShotChart zones={makeCourtZonesFixture()} points={makeShotPoints('sparse')} view="points" name="Synthetic" season="2099-00" />);
    expect(spy).toHaveBeenCalled();
  });

  it('strike zone fixtures use prepareScatter and ScatterPlot', () => {
    render(<VizPlayground />);
    expect(calledWith(STRIKEZONE_BOUNDS)).toBe(true);
    expect(screen.getByTestId('sec-strikezone').querySelectorAll('.viz-scatter-filled').length).toBeGreaterThan(0);
  });

  it('diamond fixtures use prepareScatter and ScatterPlot', () => {
    render(<VizPlayground />);
    expect(calledWith(DIAMOND_BOUNDS)).toBe(true);
    expect(screen.getByTestId('sec-diamond').querySelectorAll('.viz-scatter-filled').length).toBeGreaterThan(0);
  });

  it('no private point filtering', () => {
    const src = resolve(__dirname, '../..');
    const files: string[] = [];
    const walk = (d: string) => {
      for (const name of readdirSync(d)) {
        const p = join(d, name);
        if (statSync(p).isDirectory()) walk(p);
        else if (/\.tsx?$/.test(name) && !/\.test\./.test(name)) files.push(p);
      }
    };
    for (const d of ['viz/surfaces', 'components/nba', 'pages/dev']) walk(join(src, d));
    for (const f of files) {
      const text = readFileSync(f, 'utf8');
      expect(/Number\.isFinite\([^)]*\.(x|y)\b/.test(text), f).toBe(false);
    }
  });
});
