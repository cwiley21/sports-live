import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, within } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { RunGapArrows } from './RunGapArrows';
import { arrowWidth, hashNote, runGapView } from './fieldViewModel';
import { runGapFixtureFor } from '../../../dev-fixtures/fieldViewFixtures';
import { renderedPx } from '../../../viz/core/text';

afterEach(cleanup);

type V = ReturnType<typeof runGapView> | { kind: 'loading' } | { kind: 'error' };
const setup = (resp = runGapFixtureFor('dense'), view?: V, extra = {}) =>
  render(
    <RunGapArrows
      view={view ?? runGapView(resp)}
      hashNote={hashNote(resp.charting)}
      subjectName="Kansas City"
      season={2025}
      attribution={resp.attribution}
      {...extra}
    />,
  );

describe('RunGapArrows', () => {
  it('draws 7 arrows with proportional widths and lists the unknown gaps as text', () => {
    const resp = runGapFixtureFor('dense');
    const { container } = setup(resp);
    const gs = container.querySelectorAll('svg g[data-gap]');
    expect(gs.length).toBe(7);
    expect(container.querySelectorAll('svg path.viz-arrow-line').length).toBe(7);
    for (const g of Array.from(gs)) {
      const b = resp.buckets.find((x) => x.key === g.getAttribute('data-gap'))!;
      const w = arrowWidth(b.carries, resp.total.carries);
      expect(g.querySelector('path.viz-arrow-line')!.getAttribute('stroke-width')).toBe(String(w));
      expect(w).toBeGreaterThanOrEqual(2);
    }
    expect(container.querySelector('svg [data-gap="left_unknown_gap"]')).toBeNull();
    expect(container.textContent).toContain('Left (gap not recorded): 12 carries.');
    expect(container.textContent).toContain('Right (gap not recorded): 9 carries.');
    expect(screen.getByText('Backfield')).toBeTruthy();
  });

  it('arrow width follows max(2, 12 x share)', () => {
    expect(arrowWidth(50, 100)).toBe(6);
    expect(arrowWidth(25, 100)).toBe(3);
    expect(arrowWidth(10, 100)).toBe(2);
    expect(arrowWidth(0, 100)).toBe(2);
  });

  it('fills by success vs league and prints em dashes for nulls', () => {
    const resp = runGapFixtureFor('sparse');
    const view = runGapView(resp);
    const { container } = setup(resp, view);
    for (const a of view.arrows) {
      const g = container.querySelector(`svg g[data-gap="${a.key}"] .viz-arrow`)!;
      const want = { 'above-league': '--viz-above-league', 'below-league': '--viz-below-league', white: '--viz-white' }[a.fill];
      expect(g.getAttribute('style')).toContain(want);
    }
    const le = view.arrows.find((a) => a.key === 'left_end')!;
    expect(le.fill).toBe('white');
    expect(le.text).toMatch(/^.+ · 4 car · 2\.5 YPC · — success · — vs league$/);
    expect(container.textContent).toContain(le.text);
    const dense = runGapView(runGapFixtureFor('dense'));
    expect(dense.arrows.some((a) => a.fill === 'above-league')).toBe(true);
    expect(dense.arrows.some((a) => a.fill === 'below-league')).toBe(true);
    expect(dense.arrows[0].text).toMatch(/^.+ · \d+ car · [\d.]+ YPC · [\d.]+% success · [+-]?[\d.]+ pts vs league$/);
  });

  it('dl reconciles to total carries and flags small sample', () => {
    const resp = runGapFixtureFor('sparse');
    const view = runGapView(resp);
    const { container } = setup(resp, view);
    const dl = container.querySelector('dl')!;
    const dds = Array.from(dl.querySelectorAll('dd'));
    const sum = dds.reduce((s, d) => s + Number(/(\d+) (?:car|carries)/.exec(d.textContent ?? '')?.[1] ?? 0), 0);
    expect(sum).toBe(view.carries);
    expect(container.textContent).toContain(`${view.carries} carries`);
    expect(dl.textContent).toContain('Not recorded: 1 carries.');
    const small = view.arrows.find((a) => a.key === 'left_end')!;
    expect(small.small).toBe(true);
    expect(dl.textContent).toContain('Small sample');
    expect(dl.querySelector('dd.fv-dd--small')).toBeTruthy();
    const g = container.querySelector('svg g[data-gap="left_end"]')!;
    expect(Number(g.getAttribute('data-width'))).toBe(small.width);
    expect(container.textContent).toContain('Fewer than 10 carries');
    cleanup();
    expect(setup(runGapFixtureFor('dense')).container.textContent).not.toContain('Fewer than 10');
  });

  it('places the ball spot by hash and shows the not-charted fallback', () => {
    const lateral = (c: HTMLElement) => Number(c.querySelector('.fv-ball-spot')!.getAttribute('data-lateral'));
    const resp = runGapFixtureFor('dense');
    const withHash = (h: 'L' | 'M' | 'R', tied = false) => ({
      ...resp,
      charting: { ...resp.charting!, most_common_hash: h, hash_tied: tied },
    });
    expect(lateral(setup(withHash('R')).container)).toBeCloseTo(3.083, 2);
    cleanup();
    expect(lateral(setup(withHash('L')).container)).toBeCloseTo(-3.083, 2);
    cleanup();
    expect(lateral(setup(withHash('M')).container)).toBe(0);
    cleanup();
    const r = setup(withHash('L'));
    expect(r.container.textContent).toContain('Average defenders in box: 6.9 (70 plays charted).');
    expect(r.container.querySelector('.fv-ball-ring')).toBeTruthy();
    cleanup();
    const tied = setup(withHash('R', true));
    expect(lateral(tied.container)).toBe(0);
    expect(tied.container.textContent).toContain('Ball spot: hashes evenly split (middle shown).');
    cleanup();
    const un = setup(runGapFixtureFor('dense', false));
    expect(lateral(un.container)).toBe(0);
    expect(un.container.textContent).toContain('Ball spot: not charted');
    expect(un.container.textContent).toContain('Illustrative: hash/box not charted.');
    expect(un.container.querySelector('.viz-badge')!.textContent).toBe('Illustrative');
    expect(un.container.querySelector('.fv-ball-ring')).toBeNull();
  });

  it('states: loading, error with retry, empty, unavailable', () => {
    const onRetry = vi.fn();
    const a = setup(undefined, { kind: 'error' }, { onRetry });
    expect(within(a.container).getByRole('alert').textContent).toContain("Run gaps didn't load.");
    fireEvent.click(screen.getByRole('button', { name: 'Retry run gaps' }));
    expect(onRetry).toHaveBeenCalled();
    cleanup();
    expect(setup(undefined, { kind: 'loading' }).container.textContent).toContain('Loading run gaps');
    cleanup();
    expect(setup(runGapFixtureFor('empty')).container.textContent).toContain('No run gaps for this season.');
    cleanup();
    const un = { ...runGapFixtureFor('dense'), available: false };
    expect(setup(un).container.textContent).toContain('has no run gaps charted for 2025');
  });

  it('layout: 312 px svg, min-width 0, 11 px labels, no overflow-x scroll', () => {
    const { container } = setup();
    const css = readFileSync(join(__dirname, 'fieldViews.css'), 'utf-8');
    const svg = container.querySelector('svg')! as SVGElement;
    expect(svg.getAttribute('class')).toContain('viz-comparison-svg');
    expect(css).toMatch(/\.fv-panel\s*\{[^}]*min-width:\s*0/);
    expect(css).toMatch(/\.fv-block\s*\{[^}]*min-width:\s*0/);
    const overflow = css.match(/overflow-x:\s*[^;]+/g) ?? [];
    expect(overflow.every((o) => /visible|hidden/.test(o))).toBe(true);
    const size = parseFloat(svg.style.getPropertyValue('--viz-label-size'));
    expect(svg.getAttribute('viewBox')).toMatch(/^0 0 400 /);
    expect(Math.abs(renderedPx(size, 400, 312) - 11)).toBeLessThan(0.1);
  });

  it('figure is described by an adjacent visible summary', () => {
    const { container } = setup();
    const svg = container.querySelector('svg')!;
    const p = container.querySelector(`#${svg.getAttribute('aria-describedby')}`)!;
    expect(p.tagName).toBe('P');
    expect(p.textContent).toContain('Kansas City');
    expect(p.textContent).toContain('2025');
    expect(p.previousElementSibling?.classList.contains('viz-figure')).toBe(true);
    expect(container.querySelector('dl.fv-dl')?.getAttribute('aria-label')).toContain('Run gaps by bucket');
  });

  it('missing YPC reads No data in the summary', () => {
    const resp = runGapFixtureFor('dense');
    const view = { ...runGapView(resp), headlineYpc: '—' } as V;
    const { container } = setup(resp, view);
    const svg = container.querySelector('svg')!;
    expect(container.querySelector(`#${svg.getAttribute('aria-describedby')}`)!.textContent).toContain('No data');
  });
});
