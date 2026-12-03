import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, within } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { ThrowZoneGrid, diffLine } from './ThrowZoneGrid';
import { throwZoneView } from './fieldViewModel';
import { throwZoneFixtureFor } from '../../../dev-fixtures/fieldViewFixtures';
import { renderedPx } from '../../../viz/core/text';

afterEach(cleanup);

const dense = () => throwZoneView(throwZoneFixtureFor('dense'));
const renderGrid = (view: ReturnType<typeof throwZoneView> | { kind: 'loading' } | { kind: 'error' } = dense(), extra = {}) =>
  render(<ThrowZoneGrid view={view} subjectName="Kansas City" season={2025} {...extra} />);

const tableRows = (c: HTMLElement) => Array.from(c.querySelectorAll('table.fv-table tbody tr'));

describe('ThrowZoneGrid', () => {
  it('draws 12 cells and a 12 + Not recorded text table', () => {
    const { container } = renderGrid();
    const subject = container.querySelectorAll('svg')[0];
    expect(subject.querySelectorAll('g[data-zone]').length).toBe(12);
    const heads = Array.from(container.querySelectorAll('table thead th')).map((t) => t.textContent);
    expect(heads).toEqual(['Zone', 'Att', 'Comp %', 'EPA', 'vs league']);
    const rows = tableRows(container);
    expect(rows.length).toBe(13);
    expect(rows[12].textContent).toContain('Not recorded');
  });

  it('null completion shows an em dash, never 0', () => {
    const resp = throwZoneFixtureFor('sparse');
    const { container } = renderGrid(throwZoneView(resp));
    const row = tableRows(container).find((r) => r.textContent?.startsWith('Left · Short'))!;
    expect(row.textContent).toContain('—');
  });

  it('cell content: comp and attempts, then a signed vs-league line; same numbers in the table', () => {
    const view = dense();
    const { container } = renderGrid(view);
    const short = container.querySelector('svg g[data-zone="left-short"]')!;
    const texts = Array.from(short.querySelectorAll('text')).map((t) => t.textContent ?? '');
    const c = view.grid.find((x) => x.lane === 'left' && x.band === 'short')!;
    expect(texts[0]).toBe(`${c.compText} · ${c.attText}`);
    expect(texts[1]).toBe(diffLine(c));
    const behind = container.querySelector('svg g[data-zone="left-behind_los"]')!;
    expect(Array.from(behind.querySelectorAll('text')).map((t) => t.textContent)).toHaveLength(2);
    const row = tableRows(container).find((r) => r.textContent?.startsWith('Left · Short'))!;
    expect(row.textContent).toContain(c.compText);
    expect(row.textContent).toContain(String(c.attempts));
  });

  it('small sample: label, dashed turf cell with numbers, conditional footnote', () => {
    const resp = throwZoneFixtureFor('dense');
    const idx = resp.cells.findIndex((x) => x.lane === 'right' && x.depth === 'short');
    resp.cells[idx] = { ...resp.cells[idx], attempts: 9, completions: 5, completion_pct: 5 / 9 };
    const view = throwZoneView(resp);
    const { container } = renderGrid(view);
    const g = container.querySelector('svg g[data-zone="right-short"]')!;
    expect(g.textContent).toContain('Small sample');
    expect(g.textContent).toContain('9 att');
    expect(g.textContent).toContain('55.6%');
    const poly = g.querySelector('polygon')!;
    expect(poly.getAttribute('class')).toContain('viz-dashed');
    expect(container.textContent).toContain(
      'Fewer than 10 attempts. This is a stability flag, not a significance test.',
    );
    cleanup();
    const none = renderGrid(dense());
    expect(none.container.textContent).not.toContain('Fewer than 10 attempts');
    expect(none.container.querySelector('svg g[data-zone="left-short"]')!.textContent).not.toContain('Small sample');
  });

  it('reconciles cells plus Not recorded with the total attempts', () => {
    const view = dense();
    const { container } = renderGrid(view);
    const sum = view.grid.reduce((s, c) => s + c.attempts, 0);
    const n = Number(/Not recorded: (\d+) attempts with no lane or air yards charted\./.exec(container.textContent ?? '')?.[1]);
    expect(n).toBeGreaterThan(0);
    expect(sum + n).toBe(view.attempts);
    expect(container.textContent).toContain(`${view.attempts} attempts`);
  });

  it('selection: click and Enter toggle, Escape clears, tab order is lane then depth', () => {
    const { container } = renderGrid();
    const cells = Array.from(container.querySelectorAll('svg')[0].querySelectorAll('g[role="button"]'));
    expect(cells.map((c) => c.getAttribute('data-zone')).slice(0, 5)).toEqual([
      'left-behind_los',
      'left-short',
      'left-intermediate',
      'left-deep',
      'middle-behind_los',
    ]);
    expect(cells.every((c) => c.getAttribute('tabindex') === '0')).toBe(true);
    const target = cells[1];
    const row = () => tableRows(container)[1];
    fireEvent.click(target);
    expect(target.getAttribute('aria-pressed')).toBe('true');
    expect(row().className).toContain('fv-cell-selected');
    fireEvent.click(target);
    expect(target.getAttribute('aria-pressed')).toBe('false');
    fireEvent.keyDown(target, { key: 'Enter' });
    expect(row().className).toContain('fv-cell-selected');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(row().className).not.toContain('fv-cell-selected');
  });

  it('plain field: no zone fill colors, signs printed as text', () => {
    const view = dense();
    const { container } = renderGrid(view);
    expect(container.innerHTML).not.toMatch(/viz-zone-(above|below|neutral)/);
    for (const poly of Array.from(container.querySelectorAll('g[data-zone] polygon'))) {
      expect(poly.getAttribute('style') ?? '').toContain('var(--viz-line)');
      expect(poly.getAttribute('style') ?? '').not.toContain('--viz-tone');
    }
    for (const c of view.grid) {
      if (c.diff == null) {
        expect(diffLine(c)).toBe('—');
        continue;
      }
      const g = container.querySelectorAll('svg')[0].querySelector(`g[data-zone="${c.lane}-${c.band}"]`)!;
      const rounded = Number(c.diff.toFixed(1));
      if (rounded > 0) expect(g.textContent).toContain('▲ +');
      if (rounded < 0) expect(g.textContent).toContain('▼ -');
    }
    expect(container.textContent).toContain('▲');
    expect(container.textContent).toContain('▼');
  });

  it('sits inside the shared field view card', () => {
    const { container } = renderGrid();
    const card = container.querySelector('section.fv-card')!;
    expect(card.querySelector('.fv-card-title')!.textContent).toBe('Throw zones');
    expect(card.querySelector('.fv-card-footer')).not.toBeNull();
  });

  it('layout: 312 px svg, min-width 0, 11 px labels, no overflow-x scroll', () => {
    const { container } = renderGrid();
    const css = readFileSync(join(__dirname, 'fieldViews.css'), 'utf-8');
    const viz = readFileSync(join(__dirname, '..', '..', '..', 'viz', 'viz.css'), 'utf-8');
    const svg = container.querySelector('svg')! as SVGElement;
    expect(svg.getAttribute('class')).toContain('viz-comparison-svg');
    expect(viz).toMatch(/\.viz-comparison-svg\s*\{[^}]*width:\s*312px;[^}]*max-width:\s*100%/);
    expect(css).toMatch(/\.fv-panel\s*\{[^}]*min-width:\s*0/);
    expect(css).toMatch(/\.fv-panels\s*\{[^}]*min-width:\s*0/);
    expect(css).toMatch(/@media \(min-width: 696px\)/);
    const overflow = css.match(/overflow-x:\s*[^;]+/g) ?? [];
    expect(overflow.every((o) => /visible|hidden/.test(o))).toBe(true);
    const size = parseFloat(svg.style.getPropertyValue('--viz-label-size'));
    expect(svg.getAttribute('viewBox')).toBe('0 0 400 460');
    expect(Math.abs(renderedPx(size, 400, 312) - 11)).toBeLessThan(0.1);
  });

  it('subject panel comes before league and accessible names carry counts', () => {
    const view = dense();
    const { container } = renderGrid(view);
    const svgs = container.querySelectorAll('svg');
    expect(svgs[0].querySelector('desc')!.textContent).toBe(
      `Throw zones, Kansas City, 2025: 12 zones, ${view.attempts} attempts.`,
    );
    expect(svgs[0].getAttribute('role')).toBe('group');
    expect(svgs[1].getAttribute('role')).toBe('img');
  });

  it('states go through FieldViewStateNotice', () => {
    const onRetry = vi.fn();
    const a = renderGrid({ kind: 'error' }, { onRetry });
    expect(within(a.container).getByRole('alert').textContent).toContain("Throw zones didn't load.");
    fireEvent.click(screen.getByRole('button', { name: 'Retry throw zones' }));
    expect(onRetry).toHaveBeenCalled();
    cleanup();
    expect(renderGrid({ kind: 'loading' }).container.textContent).toContain('Loading throw zones');
    cleanup();
    const empty = renderGrid(throwZoneView(throwZoneFixtureFor('empty')));
    expect(empty.container.textContent).toContain('No throw zones for this season.');
  });

  describe('polish: text equivalent and shared selection', () => {
    it('figure is named and described by an adjacent visible summary', () => {
      const { container } = renderGrid();
      const svg = container.querySelectorAll('svg')[0];
      expect(svg.getAttribute('role')).toBe('group');
      expect(svg.getAttribute('aria-label') ?? container.querySelector(`#${svg.getAttribute('aria-labelledby')}`)?.textContent).toBeTruthy();
      const p = container.querySelector(`#${svg.getAttribute('aria-describedby')}`)!;
      expect(p.tagName).toBe('P');
      expect(p.textContent).toContain('Kansas City');
      expect(p.textContent).toContain('2025');
      expect(p.previousElementSibling?.classList.contains('viz-figure')).toBe(true);
    });

    it('outside pointerdown clears the pin, inside does not; tooltip shows the cell label', () => {
      const { container } = renderGrid();
      const cell = container.querySelectorAll('svg')[0].querySelectorAll('g[role="button"]')[1];
      fireEvent.click(cell);
      expect(cell.getAttribute('aria-pressed')).toBe('true');
      const tip = container.querySelector('.viz-tooltip');
      if (tip) expect(tip.textContent).toContain((cell.getAttribute('aria-label') ?? '').split(':')[0]);
      fireEvent.pointerDown(cell);
      expect(cell.getAttribute('aria-pressed')).toBe('true');
      fireEvent.pointerDown(document.body);
      expect(cell.getAttribute('aria-pressed')).toBe('false');
    });

    it('keeps the hidden table caption and imports Analytics.css explicitly', () => {
      const { container } = renderGrid();
      expect(container.querySelector('table caption.ax-sr-only')).not.toBeNull();
      const src = readFileSync(join(__dirname, 'ThrowZoneGrid.tsx'), 'utf-8');
      expect(src).toContain('styles/Analytics.css');
      expect(container.querySelectorAll('svg')[0].querySelectorAll('g[role="button"]').length).toBe(12);
    });
  });
});
