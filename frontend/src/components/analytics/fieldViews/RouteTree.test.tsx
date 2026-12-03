import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, within } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { RouteTree } from './RouteTree';
import { routeSeasonPlan } from './fieldViewModel';
import { routeFixtureFor } from '../../../dev-fixtures/fieldViewFixtures';
import { renderedPx } from '../../../viz/core/text';

afterEach(cleanup);

type V = Parameters<typeof RouteTree>[0]['view'];
const setup = (view: V = routeFixtureFor('dense'), extra = {}) =>
  render(<RouteTree view={view} subjectName="Tyreek" season={2025} {...extra} />);

describe('RouteTree', () => {
  it('draws one branch per route with the label text and escaped route text', () => {
    const resp = routeFixtureFor('dense');
    const { container } = setup(resp);
    expect(container.querySelectorAll('svg g.fv-route-branch').length).toBe(resp.routes.length);
    expect(container.textContent).toContain('Slant · 40 tgt · 72.5% catch · 0.20 EPA/tgt');
    expect(container.textContent).toContain('Go · 30 tgt · 36.7% catch · 0.20 EPA/tgt');
    cleanup();
    const sparse = setup(routeFixtureFor('sparse'));
    expect(sparse.container.textContent).toContain('Wheel · 0 tgt · — catch · — EPA/tgt');
    cleanup();
    const evil = routeFixtureFor('dense');
    evil.routes = [{ route: '<img src=x onerror=alert(1)>', targets: 5, catches: 2, epa_sum: 1, epa_per_target: 0.2 }];
    evil.total = { targets: 5, catches: 2, epa_sum: 1 };
    const e = setup(evil);
    expect(e.container.querySelector('img')).toBeNull();
    expect(e.container.textContent).toContain('<img src=x onerror=alert(1)> · 5 tgt');
  });

  it('is always Illustrative and geometry comes only from fixed templates', () => {
    const a = routeFixtureFor('dense');
    const b = routeFixtureFor('dense');
    b.routes = b.routes.map((r) => ({ ...r, targets: r.targets * 3, catches: r.catches * 2, epa_per_target: 9 }));
    const { container } = setup(a);
    expect(container.querySelector('.viz-badge')!.textContent).toBe('Illustrative');
    expect(container.textContent).toContain('Illustrative route shapes, not tracked paths.');
    const paths = (c: HTMLElement) => Array.from(c.querySelectorAll('svg path.viz-path-line')).map((p) => p.getAttribute('d'));
    const first = paths(container);
    cleanup();
    expect(paths(setup(b).container)).toEqual(first);
    cleanup();
    const unknown = routeFixtureFor('dense');
    unknown.routes = [{ ...unknown.routes[0], route: 'Zig Zag' }];
    expect(paths(setup(unknown).container).length).toBe(2);
  });

  it('season label for fallback and unavailable text', () => {
    const resp = { ...routeFixtureFor('dense'), season: 2025 };
    const plan = routeSeasonPlan({ available: false, season: 2026, last_completed_season: 2025 });
    expect(plan.label).toBe('Last completed season (2025)');
    expect(setup(resp, { seasonLabel: plan.label }).container.textContent).toContain('Last completed season (2025)');
    cleanup();
    const un = { ...routeFixtureFor('dense'), available: false, routes: [] };
    expect(setup(un).container.textContent).toContain('Tyreek has no routes charted for 2025.');
  });

  it('states: loading, error with retry, empty', () => {
    const onRetry = vi.fn();
    const a = setup({ kind: 'error' }, { onRetry });
    expect(within(a.container).getByRole('alert').textContent).toContain("Routes didn't load.");
    fireEvent.click(screen.getByRole('button', { name: 'Retry routes' }));
    expect(onRetry).toHaveBeenCalled();
    cleanup();
    expect(setup({ kind: 'loading' }).container.textContent).toContain('Loading routes');
    cleanup();
    expect(setup(routeFixtureFor('empty')).container.textContent).toContain('No routes for this season.');
  });

  it('layout: 312 px svg, min-width 0, 11 px labels, no overflow-x scroll', () => {
    const { container } = setup();
    const css = readFileSync(join(__dirname, 'fieldViews.css'), 'utf-8');
    const svg = container.querySelector('svg')! as SVGElement;
    expect(svg.getAttribute('class')).toContain('viz-comparison-svg');
    expect(css).toMatch(/\.fv-panel\s*\{[^}]*min-width:\s*0/);
    const overflow = css.match(/overflow-x:\s*[^;]+/g) ?? [];
    expect(overflow.every((o) => /visible|hidden/.test(o))).toBe(true);
    const size = parseFloat(svg.style.getPropertyValue('--viz-label-size'));
    expect(svg.getAttribute('viewBox')).toMatch(/^0 0 400 /);
    expect(Math.abs(renderedPx(size, 400, 312) - 11)).toBeLessThan(0.1);
  });

  it('figure is described by an adjacent summary that labels the shapes illustrative', () => {
    const { container } = setup();
    const svg = container.querySelector('svg')!;
    const p = container.querySelector(`#${svg.getAttribute('aria-describedby')}`)!;
    expect(p.tagName).toBe('P');
    expect(p.textContent).toContain('Illustrative route shapes, not tracked paths.');
    expect(p.textContent).toContain('Tyreek');
    expect(p.previousElementSibling?.classList.contains('viz-figure')).toBe(true);
    expect(container.querySelector('dl.fv-dl')?.getAttribute('aria-label')).toContain('Routes, Tyreek');
  });
});
