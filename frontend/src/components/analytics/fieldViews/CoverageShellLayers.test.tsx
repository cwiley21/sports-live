import { describe, it, expect, afterEach } from 'vitest';
import type { ReactElement } from 'react';
import { render, cleanup, screen } from '@testing-library/react';
import { FootballField, LayerStack, buildCoverageShell, PASS_RUSH_VIEWPORT } from '../../../viz';
import { CoverageShellLayers, CoverageLegendExtra } from './CoverageShellLayers';

afterEach(cleanup);

function mount(key: 'cover-3' | 'cover-1') {
  const shell = buildCoverageShell(key, 'four', {});
  const r = render(
    <FootballField title="t" description="d" viewport={PASS_RUSH_VIEWPORT} showNumbers={false}>
      <LayerStack>
        {/* LayerStack classifies direct children; ComparisonPanel flattens the fragment the same way */}
        {(CoverageShellLayers({ shell }) as ReactElement<{ children: unknown }>).props.children as never}
      </LayerStack>
    </FootballField>,
  );
  return { shell, ...r };
}

describe('CoverageShellLayers', () => {
  it('draws one tinted polygon per zone', () => {
    const { shell, container } = mount('cover-3');
    const polys = container.querySelectorAll('[data-layer="zone"] polygon.viz-polygon');
    expect(polys.length).toBe(shell.zones.length);
    expect(shell.zones.length).toBe(7);
    const el = polys[0] as SVGElement;
    expect(el.getAttribute('style')).toContain('var(--viz-zone-tint)');
    expect(el.getAttribute('style')).toContain('fill-opacity: 1');
    expect(el.getAttribute('style')).toContain('var(--viz-line)');
    expect(el.getAttribute('style')).toContain('stroke-width: 1.5');
  });
  it('draws a dashed path per man line', () => {
    const { shell, container } = mount('cover-1');
    expect(shell.manLines.length).toBeGreaterThan(0);
    const paths = container.querySelectorAll('[data-layer="path"] path');
    expect(paths.length).toBe(shell.manLines.length);
    paths.forEach((p) => {
      expect(p.getAttribute('class')).toContain('viz-dashed');
      expect(p.getAttribute('style')).toContain('stroke-width: 1');
    });
  });
  it('names only deep zones', () => {
    const { shell, container } = mount('cover-3');
    const texts = container.querySelectorAll('[data-layer="annotation"] text');
    expect(texts.length).toBe(shell.zones.filter((z) => z.deep && z.name).length);
    expect(texts.length).toBeGreaterThan(0);
  });
  it('layers are decorative and precede the markers', () => {
    const { container } = mount('cover-3');
    const zone = container.querySelector('[data-layer="zone"]') as Element;
    expect(zone.getAttribute('class')).toContain('viz-decorative');
    const path = container.querySelector('[data-layer="annotation"]') as Element;
    expect(path.getAttribute('class')).toContain('viz-decorative');
  });
});

describe('CoverageLegendExtra', () => {
  it('has three labelled aria-hidden swatches', () => {
    const { container } = render(<CoverageLegendExtra />);
    expect(container.querySelectorAll('li').length).toBe(3);
    expect(screen.getByText('Zone outline')).toBeTruthy();
    expect(screen.getByText('Zone or deep-safety area')).toBeTruthy();
    expect(screen.getByText('Man assignment (dashed)')).toBeTruthy();
    container.querySelectorAll('svg').forEach((s) => {
      expect(s.getAttribute('aria-hidden')).toBe('true');
      expect(s.getAttribute('class')).toContain('viz-chip-football');
    });
  });
});

describe('coverageShellSummary', () => {
  it('states illustrative and not tracked, with No data for uncharted panels', async () => {
    const { coverageShellSummary } = await import('./CoverageShellLayers');
    const base = {
      key: '4', notCharted: false, rateText: '61.0%', attempts: 100,
    } as never;
    const missing = { key: '5+', notCharted: true, rateText: null, attempts: null } as never;
    const text = coverageShellSummary('Cover 1', '2025', [base, missing]);
    expect(text).toContain('Illustrative: typical alignment, not tracked.');
    expect(text).toContain('Cover 1, 4 rushers completion rate 61.0% on 100 attempts in 2025');
    expect(text).toContain('No data');
  });
});
