import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import type { ShotZone } from '../../api/nbaAnalytics';

// A bad coordinate in the built spec must degrade to a notice, never crash the page (27 WR-01).
vi.mock('../../viz', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../viz')>();
  return {
    ...mod,
    buildNbaScene: (input: Parameters<typeof mod.buildNbaScene>[0]) => {
      const scene = mod.buildNbaScene(input);
      for (const layer of scene.layers) {
        if (layer.type === 'zone' && layer.cells[0]?.label) layer.cells[0].label.x = Number.NaN;
      }
      return scene;
    },
  };
});

import { NbaShotChart } from './NbaShotChart';

afterEach(cleanup);

const zones: ShotZone[] = [{ zone: 'Mid-Range', fga: 100, fgm: 45, pct: 0.45, league_pct: 0.4, delta: 0.05 }];

describe('NbaShotChart with an invalid spec', () => {
  it('renders a status notice in place of the court, without throwing', () => {
    render(<NbaShotChart zones={zones} view="zones" name="Test Player" season="2025-26" />);
    expect(screen.getByRole('status').textContent).toBe('Chart unavailable for this selection.');
    expect(screen.queryByRole('img')).toBeNull();
    expect(document.querySelector('path.viz-zone')).toBeNull();
  });

  it('keeps the same measured wrapper element when an invalid view switches to a valid one', () => {
    const { container, rerender } = render(<NbaShotChart zones={zones} view="zones" name="Test Player" season="2025-26" />);
    const wrap = container.querySelector('.axn-court');
    rerender(<NbaShotChart zones={zones} view="points" points={[]} name="Test Player" season="2025-26" />);
    expect(container.querySelector('.axn-court')).toBe(wrap);
  });
});
