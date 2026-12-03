import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, within, act } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import type { ShotPoint, ShotZone } from '../../api/nbaAnalytics';
import { NbaShotChart } from './NbaShotChart';

// Port parity tests for the NBA shot chart (UI-SPEC preserved-behavior checklist).
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const z = (zone: string, fga: number, fgm: number, delta: number | null): ShotZone => ({
  zone,
  fga,
  fgm,
  pct: fga ? fgm / fga : 0,
  league_pct: delta === null ? null : 0.4,
  delta,
});

const ZONES: ShotZone[] = [
  z('Restricted Area', 120, 78, 0.04),
  z('In The Paint (Non-RA)', 60, 24, -0.02),
  z('Mid-Range', 100, 45, 0.05),
  z('Left Corner 3', 30, 12, 0.01),
  z('Right Corner 3', 25, 9, null),
  z('Above the Break 3', 90, 33, 0.03),
  z('Backcourt', 1, 0, null),
];

const props = { name: 'Test Player', season: '2025-26' };
const paths = (c: HTMLElement) => Array.from(c.querySelectorAll<SVGPathElement>('path.viz-zone'));
const pathFor = (c: HTMLElement, zone: string) => c.querySelector<SVGPathElement>(`path.viz-zone[data-zone="${zone}"]`)!;
const labelTexts = (c: HTMLElement, zone: string) =>
  Array.from(c.querySelectorAll<SVGTextElement>(`g.viz-zone-label[data-zone="${zone}"] text`));

const stubWidth = (px: number) =>
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(px);

const pt = (x: number, y: number, made: boolean): ShotPoint => ({ x, y, made });

describe('NbaShotChart accessible name', () => {
  it('names the zones view with the best zone, and omits the sentence with no attempts', () => {
    const { rerender } = render(<NbaShotChart zones={ZONES} view="zones" {...props} />);
    expect(screen.getByRole('group').getAttribute('aria-label')).toBe(
      'Shot chart by zone, Test Player, 2025-26. Best zone Mid-Range, 45.0%. Every zone is listed in the table above.',
    );
    rerender(<NbaShotChart zones={ZONES.map((s) => z(s.zone, 0, 0, null))} view="zones" {...props} />);
    const label = screen.getByRole('img').getAttribute('aria-label')!;
    expect(label).not.toContain('Best zone');
    expect(label).toBe('Shot chart by zone, Test Player, 2025-26. Every zone is listed in the table above.');
    expect(paths(document.body)).toHaveLength(0);
  });

  it('names the points view with the drawn count (out of court shots dropped)', () => {
    const points = [pt(0, 50, true), pt(100, 120, false), pt(-100, 200, true), pt(9000, 9000, true)];
    render(<NbaShotChart zones={ZONES} points={points} view="points" {...props} />);
    expect(screen.getByRole('img').getAttribute('aria-label')).toBe(
      'Makes and misses shot chart, Test Player, 2025-26. 3 shots plotted. Every zone is listed in the table above.',
    );
  });

  it('caps the drawn points at 2500', () => {
    const points = Array.from({ length: 3000 }, (_, i) => pt((i % 40) - 20, 100 + (i % 50), true));
    const { container } = render(<NbaShotChart zones={ZONES} points={points} view="points" {...props} />);
    expect(screen.getByRole('img').getAttribute('aria-label')).toContain('2500 shots plotted');
    expect(container.querySelectorAll('.axn-court circle.viz-scatter-filled')).toHaveLength(2500);
  });

  it('names the court once: a group when marks are focusable, an image otherwise', () => {
    const { container, rerender } = render(<NbaShotChart zones={ZONES} view="zones" {...props} />);
    // Zones: focusable zone buttons, so a group with a visible (not aria-hidden) svg.
    expect(screen.queryAllByRole('img')).toHaveLength(0);
    const groups = screen.getAllByRole('group');
    expect(groups).toHaveLength(1);
    expect(groups[0].classList.contains('axn-court')).toBe(true);
    expect(container.querySelector('svg.viz-court')!.hasAttribute('aria-hidden')).toBe(false);
    // Points: no focusable marks, so a single image role with a decorative svg.
    rerender(<NbaShotChart zones={ZONES} points={[pt(0, 50, true)]} view="points" {...props} />);
    const imgs = screen.getAllByRole('img');
    expect(imgs).toHaveLength(1);
    expect(imgs[0].classList.contains('axn-court')).toBe(true);
    expect(container.querySelector('svg.viz-court')!.getAttribute('aria-hidden')).toBe('true');
  });
});

describe('NbaShotChart points text equivalents', () => {
  const dense = Array.from({ length: 2500 }, (_, i) => pt((i % 40) - 20, 100 + (i % 50), i % 2 === 0));

  it('keeps the wrapper name and describes it with a visible summary below the court', () => {
    const points = [pt(0, 50, true), pt(100, 120, false), pt(-100, 200, true)];
    const { container } = render(<NbaShotChart zones={ZONES} points={points} view="points" {...props} />);
    const court = container.querySelector('.axn-court')!;
    expect(court.getAttribute('role')).toBe('img');
    expect(court.getAttribute('aria-label')).toContain('Makes and misses shot chart');
    const summary = document.getElementById(court.getAttribute('aria-describedby')!)!;
    expect(summary.tagName).toBe('P');
    expect(summary.textContent).toContain('2 makes and 1 misses');
    expect(summary.textContent).toContain('Test Player');
    expect(court.compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('adds a hidden per-zone table with the subject and season in the caption', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={dense} view="points" {...props} />);
    const table = container.querySelector('table.ax-sr-only')!;
    expect(table.querySelector('caption')!.textContent).toBe('Shots by zone, Test Player, 2025-26');
    const rows = table.querySelectorAll('tbody tr');
    expect(rows).toHaveLength(ZONES.length);
    expect(rows[2].textContent).toBe('Mid-Range4510045.0%');
  });

  it('has no per-mark tab stops or roles with 2,500 marks', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={dense} view="points" {...props} />);
    const court = container.querySelector('.axn-court')!;
    // 1,250 makes are circles, 1,250 misses are crosses: 2,500 marks in all.
    expect(court.querySelectorAll('circle.viz-scatter-filled')).toHaveLength(1250);
    expect(court.querySelectorAll('g.viz-scatter-cross')).toHaveLength(1250);
    expect(court.querySelectorAll('[tabindex]')).toHaveLength(0);
    expect(court.querySelectorAll('[role="button"]')).toHaveLength(0);
  });

  it('renders a markup-like name as text', () => {
    const name = '<img src=x onerror=alert(1)>';
    const { container } = render(
      <NbaShotChart zones={ZONES} points={[pt(0, 50, true)]} view="points" name={name} season="2025-26" />,
    );
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('p.viz-comparison-caption')!.textContent).toContain(name);
    expect(container.querySelector('table caption')!.textContent).toContain(name);
  });

  it('shows the empty status and no table or summary without points', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={[]} view="points" {...props} />);
    expect(screen.getByRole('status').textContent).toBe('No makes or misses to plot for this season.');
    expect(container.querySelector('table')).toBeNull();
    expect(container.querySelector('.axn-court')!.hasAttribute('aria-describedby')).toBe(false);
  });
});

describe('NbaShotChart zones', () => {
  it('draws only zones with attempts that have a shape', () => {
    const zones = [...ZONES.slice(0, 5), z('Above the Break 3', 0, 0, null), z('Backcourt', 40, 10, 0.1)];
    const { container } = render(<NbaShotChart zones={zones} view="zones" {...props} />);
    expect(paths(container).map((p) => p.getAttribute('data-zone')).sort()).toEqual(
      ['In The Paint (Non-RA)', 'Left Corner 3', 'Mid-Range', 'Restricted Area', 'Right Corner 3'],
    );
    expect(container.querySelector('g.viz-zone-label[data-zone="Backcourt"]')).toBeNull();
    expect(container.querySelector('g.viz-zone-label[data-zone="Above the Break 3"]')).toBeNull();
  });

  it('draws the highlighted zone drawn last and re-orders when the key changes', () => {
    const { container, rerender } = render(
      <NbaShotChart zones={ZONES} view="zones" highlightKey="Restricted Area" {...props} />,
    );
    let all = paths(container);
    expect(all[all.length - 1].getAttribute('data-zone')).toBe('Restricted Area');
    expect(all[all.length - 1].classList.contains('is-highlighted')).toBe(true);
    rerender(<NbaShotChart zones={ZONES} view="zones" highlightKey="Mid-Range" {...props} />);
    all = paths(container);
    expect(all[all.length - 1].getAttribute('data-zone')).toBe('Mid-Range');
    expect(container.querySelectorAll('path.is-highlighted')).toHaveLength(1);
  });

  it('maps the gap to fill opacity and tone', () => {
    const zones = [
      z('Restricted Area', 50, 30, 0.1),
      z('Mid-Range', 50, 20, -0.05),
      z('Left Corner 3', 50, 20, null),
      z('Above the Break 3', 50, 20, 0),
    ];
    const { container } = render(<NbaShotChart zones={zones} view="zones" {...props} />);
    const op = (zone: string) => parseFloat(pathFor(container, zone).style.fillOpacity);
    expect(op('Restricted Area')).toBeCloseTo(0.67, 5);
    expect(pathFor(container, 'Restricted Area').classList.contains('viz-zone--above')).toBe(true);
    expect(op('Mid-Range')).toBeCloseTo(0.395, 5);
    expect(pathFor(container, 'Mid-Range').classList.contains('viz-zone--below')).toBe(true);
    expect(op('Left Corner 3')).toBeCloseTo(0.12, 5);
    expect(pathFor(container, 'Left Corner 3').classList.contains('viz-zone--below')).toBe(true);
    expect(pathFor(container, 'Above the Break 3').classList.contains('viz-zone--below')).toBe(true);
  });

  it('reports hover through onHighlight', () => {
    const onHighlight = vi.fn();
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" onHighlight={onHighlight} {...props} />);
    const p = pathFor(container, 'Mid-Range');
    fireEvent.mouseEnter(p);
    expect(onHighlight).toHaveBeenLastCalledWith('Mid-Range');
    fireEvent.mouseLeave(p);
    expect(onHighlight).toHaveBeenLastCalledWith(null);
  });

  it('follows the label rules at 480px', () => {
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" {...props} />);
    const texts = labelTexts(container, 'Restricted Area').map((t) => t.textContent);
    expect(texts[0]).toBe('Restricted');
    expect(texts[1]).toBe('area');
    expect(texts).toHaveLength(5);
    expect(texts[2]).toBe('65.0%');
    expect(texts[3]).toMatch(/vs lg$/);
    expect(texts[4]).toMatch(/120/);
    // Narrow corner zones keep the name only.
    expect(labelTexts(container, 'Left Corner 3').map((t) => t.textContent)).toEqual(['Left corner 3']);
  });

  it('drops delta and sample lines in the label rules at 312px', () => {
    stubWidth(312);
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" {...props} />);
    for (const t of container.querySelectorAll('g.viz-zone-label text')) {
      expect(t.textContent).not.toMatch(/vs lg$/);
      expect(t.classList.contains('viz-zone-text--sample')).toBe(false);
    }
    expect(labelTexts(container, 'Restricted Area').map((t) => t.textContent)).toEqual(['Restricted', 'area', '65.0%']);
    expect(labelTexts(container, 'Right Corner 3')).toHaveLength(1);
  });

  it.each([480, 312])('keeps font sizes at 11 and 13 CSS px at %ipx', (w) => {
    if (w !== 480) stubWidth(w);
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" {...props} />);
    const texts = labelTexts(container, 'Restricted Area');
    for (const t of texts) {
      const fs = parseFloat(t.getAttribute('font-size')!);
      const px = (fs * w) / 52;
      expect(px).toBeCloseTo(t.classList.contains('viz-zone-text--value') ? 13 : 11, 2);
      expect((parseFloat(t.getAttribute('stroke-width')!) * w) / 52).toBeCloseTo(3, 2);
    }
    const y0 = parseFloat(texts[0].getAttribute('y')!);
    const y1 = parseFloat(texts[1].getAttribute('y')!);
    expect(y1 - y0).toBeCloseTo(1.25 * parseFloat(texts[0].getAttribute('font-size')!), 4);
  });

  it('draws leader lines with dots for the three leader zones only', () => {
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" {...props} />);
    expect(container.querySelectorAll('line.viz-zone-leader')).toHaveLength(3);
    expect(container.querySelectorAll('circle.viz-zone-leader-dot')).toHaveLength(3);
    const without = ZONES.map((s) => (s.zone === 'Left Corner 3' ? z(s.zone, 0, 0, null) : s));
    cleanup();
    const second = render(<NbaShotChart zones={without} view="zones" {...props} />);
    expect(second.container.querySelectorAll('line.viz-zone-leader')).toHaveLength(2);
  });

  it('italicizes the value of a small sample only', () => {
    const zones = [z('Restricted Area', 12, 6, 0.01), z('Mid-Range', 25, 10, 0.01)];
    const { container } = render(<NbaShotChart zones={zones} view="zones" {...props} />);
    const value = (zone: string) => labelTexts(container, zone).find((t) => t.classList.contains('viz-zone-text--value'))!;
    expect(value('Restricted Area').classList.contains('is-italic')).toBe(true);
    expect(value('Mid-Range').classList.contains('is-italic')).toBe(false);
  });
});

describe('NbaShotChart points and legend', () => {
  const points = [pt(0, 100, true), pt(50, 150, false), pt(-50, 150, false), pt(20, 80, true)];

  it('draws misses before makes as crosses and circles, with no zone paths', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={points} view="points" {...props} />);
    const circles = container.querySelectorAll('.axn-court circle.viz-scatter-filled');
    const crosses = container.querySelectorAll('.axn-court g.viz-scatter-cross');
    expect(circles).toHaveLength(2);
    expect(crosses).toHaveLength(2);
    for (const c of crosses) {
      for (const k of circles) {
        expect(c.compareDocumentPosition(k) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      }
    }
    expect(paths(container)).toHaveLength(0);
  });

  it('shows the zone legend in the zones view only, and make and miss in the points view only', () => {
    const { rerender } = render(<NbaShotChart zones={ZONES} view="zones" {...props} />);
    for (const text of [
      'Compared with league FG%',
      '10 pts or more below',
      'Near league',
      '10 pts or more above',
      'Solid outline: above league. Dashed outline: below league.',
      'Italic value: fewer than 20 shots.',
      'Not shaded: no shots.',
      'Shading shows the gap to league FG%. Darker is a larger gap.',
    ]) {
      expect(screen.getByText(text)).toBeTruthy();
    }
    expect(screen.queryByText('Make')).toBeNull();
    rerender(<NbaShotChart zones={ZONES} points={points} view="points" {...props} />);
    expect(screen.getByText('Make')).toBeTruthy();
    expect(screen.getByText('Miss')).toBeTruthy();
    expect(screen.queryByText('Near league')).toBeNull();
  });

  it('shows a status line for zero points, never while points are loading', () => {
    const { rerender } = render(<NbaShotChart zones={ZONES} points={[]} view="points" {...props} />);
    expect(screen.getByRole('status').textContent).toBe('No makes or misses to plot for this season.');
    expect(screen.getByRole('img').getAttribute('aria-label')).toContain('0 shots plotted');
    rerender(<NbaShotChart zones={ZONES} view="points" {...props} />);
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('reads a loading phrase, not "0 shots plotted", while points are pending', () => {
    render(<NbaShotChart zones={ZONES} view="points" {...props} />);
    const label = screen.getByRole('img').getAttribute('aria-label') ?? '';
    expect(label).toContain('Loading makes and misses');
    expect(label).not.toContain('shots plotted');
  });

  it('never lets the accent reach the DOM', () => {
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" accent="#ff00ff" {...props} />);
    expect(container.innerHTML.toLowerCase()).not.toContain('ff00ff');
    expect(container.innerHTML).not.toContain('--ax-accent');
    expect(within(container).getByRole('group')).toBeTruthy();
  });
});

describe('NbaShotChart CSS sources', () => {
  const read = (rel: string) => readFileSync(resolve(process.cwd(), rel), 'utf8');

  it('sizes the court for 360px without sideways scroll hacks', () => {
    const css = read('src/styles/AnalyticsNba.css');
    const rule = /\.axn-court\s*\{([^}]*)\}/.exec(css)![1];
    expect(rule).toContain('width: 100%');
    expect(rule).toContain('max-width: 480px');
    expect(rule).toContain('min-width: 0');
    expect(rule).toContain('aspect-ratio: 52 / 49');
    for (const src of [css, read('src/viz/viz.css')]) {
      expect(src).not.toContain('overflow-x: hidden');
      expect(src).not.toContain('overflow: visible');
    }
  });
});

describe('NbaShotChart hex view', () => {
  const many = (x: number, y: number, n: number, made: number): ShotPoint[] =>
    Array.from({ length: n }, (_, i) => pt(x, y, i < made));
  // 25 shots at the rim (not small, above league), 3 mid-range (small), 4 in the corner zone with no league figure.
  const HEX_POINTS: ShotPoint[] = [
    ...many(0, 0, 25, 15),
    ...many(0, 150, 3, 1),
    ...many(230, 0, 4, 2),
    pt(9000, 9000, true),
  ];
  const rows = () => Array.from(document.querySelectorAll<HTMLTableRowElement>('.axn-hex__table tbody tr'));
  const readout = () => document.querySelector('.axn-hex__readout')!.textContent ?? '';

  it('names the chart with the plotted count and hex count, and shows the loading form', () => {
    const { rerender } = render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    const n = rows().length;
    expect(n).toBeGreaterThan(1);
    expect(screen.getByRole('group').getAttribute('aria-label')).toBe(
      `Hex shot chart, Test Player, 2025-26. 32 shots in ${n} hexes. Every hex is listed in the table below.`,
    );
    rerender(<NbaShotChart zones={ZONES} view="hex" {...props} />);
    expect(screen.getByRole('img').getAttribute('aria-label')).toBe(
      'Hex shot chart, Test Player, 2025-26. Loading hexes. Every hex is listed in the table below.',
    );
  });

  it('table has a caption with subject and season, rows with tabindex 0 and hex paths that are tab stops at 50 bins or fewer', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    expect(screen.getByText('Shooting by hex, Test Player, 2025-26')).toBeTruthy();
    expect(container.querySelector('.ax-table-wrap .axn-hex__table')).toBeTruthy();
    expect(rows().every((r) => r.getAttribute('tabindex') === '0')).toBe(true);
    const hexes = container.querySelectorAll('.viz-hex-layer path.viz-hex');
    expect(hexes.length).toBe(rows().length);
    hexes.forEach((h) => {
      expect(h.getAttribute('tabindex')).toBe('0');
      expect(h.getAttribute('role')).toBe('button');
    });
    expect(container.querySelectorAll('g.viz-zone-label').length).toBe(0);
  });

  it('focusing a row updates the readout, blur returns the prompt', () => {
    render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    expect(readout()).toContain('Focus or tap a table row or hex');
    const first = rows()[0];
    fireEvent.focus(first);
    expect(readout()).toContain('vs league (zone)');
    expect(readout()).toContain('made');
    fireEvent.blur(first);
    expect(readout()).toContain('Focus or tap a table row or hex');
  });

  it('focusing a row after a tap replaces the sticky selection (most recent interaction wins)', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    const all = rows();
    expect(all.length).toBeGreaterThan(1);
    const hexes = container.querySelectorAll<SVGPathElement>('path.viz-hex');
    fireEvent.click(hexes[0]);
    const tapped = readout();
    const last = all[all.length - 1];
    fireEvent.focus(last);
    const area = last.querySelector('th')!.textContent!;
    expect(readout()).toContain(area);
    expect(readout()).not.toBe(tapped);
    // The selection is gone, not just shadowed: blur returns the prompt.
    fireEvent.blur(last);
    expect(readout()).toContain('Focus or tap a table row or hex');
  });

  it('a tapped hex is sticky, tapping again or the court background or Escape clears it', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    const hex = container.querySelector<SVGPathElement>('path.viz-hex')!;
    fireEvent.click(hex);
    expect(readout()).not.toContain('Focus or tap a table row or hex');
    fireEvent.click(container.querySelector('path.viz-hex')!);
    expect(readout()).toContain('Focus or tap a table row or hex');
    fireEvent.click(container.querySelector('path.viz-hex')!);
    fireEvent.click(container.querySelector('.axn-court')!);
    expect(readout()).toContain('Focus or tap a table row or hex');
    fireEvent.click(container.querySelector('path.viz-hex')!);
    fireEvent.keyDown(container.querySelector('.axn-hex__chart')!, { key: 'Escape' });
    expect(readout()).toContain('Focus or tap a table row or hex');
  });

  it('small samples are italic in the table, named in the cell and the readout, and drawn dashed', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    const small = rows().filter((r) => r.textContent!.includes('Small sample'));
    expect(small.length).toBeGreaterThan(0);
    expect(small[0].querySelector('.axn-hex__small')).toBeTruthy();
    expect(container.querySelectorAll('.viz-hex-layer path.viz-hex--small').length).toBe(small.length);
    fireEvent.focus(small[0]);
    expect(readout()).toContain('Fewer than 20 shots, so this rate is unstable.');
  });

  it('a hex with no league figure shows a dash and no arrow', () => {
    render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    const noLeague = rows().find((r) => r.cells[3].textContent === '—')!;
    expect(noLeague).toBeTruthy();
    expect(noLeague.cells[4].textContent).toBe('—');
    expect(noLeague.textContent).not.toMatch(/[▲▼]/);
    fireEvent.focus(noLeague);
    expect(readout()).toContain('vs league (zone): —');
    expect(readout()).toContain('No league figure for this zone.');
    expect(readout()).not.toMatch(/[▲▼]/);
  });

  it('prints signed pts and uses no causal words', () => {
    render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    const text = document.body.textContent ?? '';
    expect(text).toMatch(/▲ \+\d+\.\d pts/);
    expect(text).not.toMatch(/\b(causes?|caused|because|drives|driven|leads to|due to)\b/i);
  });

  it('legend lists the hex entries and empty points show the status', () => {
    const { rerender } = render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    const legend = document.body.textContent ?? '';
    expect(legend).toContain('Hex size: shots taken. Bigger hex, more shots. Size only, no color.');
    expect(legend).toContain('1 shot');
    expect(legend).toContain('25 shots');
    expect(legend).toContain('Dashed outline: fewer than 20 shots. Shown, not hidden.');
    expect(legend).toContain('Not drawn: no shots.');
    rerender(<NbaShotChart zones={ZONES} points={[]} view="hex" {...props} />);
    expect(screen.getByRole('status').textContent).toBe('No makes or misses to plot for this season.');
    expect(screen.getByRole('img').getAttribute('aria-label')).toContain('0 shots in 0 hexes');
  });

  it('switching view clears the selection', () => {
    const { container, rerender } = render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    fireEvent.click(container.querySelector('path.viz-hex')!);
    rerender(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="zones" {...props} />);
    rerender(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    expect(readout()).toContain('Focus or tap a table row or hex');
  });
});

describe('NbaShotChart shared selection (Zones and Hex)', () => {
  const tooltip = (c: HTMLElement) => c.querySelector('.viz-tooltip');
  const HEX_FEW: ShotPoint[] = [
    ...Array.from({ length: 25 }, (_, i) => pt(0, 0, i < 15)),
    ...Array.from({ length: 3 }, (_, i) => pt(0, 150, i < 1)),
  ];
  // A grid wide enough to produce more than 50 hex bins.
  const HEX_MANY: ShotPoint[] = [];
  for (let x = -230; x <= 230; x += 20) for (let y = 0; y <= 400; y += 20) HEX_MANY.push(pt(x, y, (x + y) % 40 === 0));

  it('zone paths are focusable buttons that pin, show the tooltip and clear on Escape', () => {
    const onHighlight = vi.fn();
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" onHighlight={onHighlight} {...props} />);
    const all = paths(container);
    expect(all.length).toBeLessThanOrEqual(50);
    all.forEach((p) => {
      expect(p.getAttribute('role')).toBe('button');
      expect(p.getAttribute('tabindex')).toBe('0');
      expect(p.getAttribute('aria-label')).toBeTruthy();
    });
    const mid = pathFor(container, 'Mid-Range');
    fireEvent.keyDown(mid, { key: 'Enter' });
    expect(mid.getAttribute('aria-pressed')).toBe('true');
    expect(paths(container).filter((p) => p.getAttribute('aria-pressed') === 'true')).toHaveLength(1);
    expect(tooltip(container)!.textContent).toContain('Mid-Range');
    expect(tooltip(container)!.textContent).toContain('45 of 100 made');
    fireEvent.keyDown(mid, { key: 'Escape' });
    expect(mid.getAttribute('aria-pressed')).toBe('false');
    expect(tooltip(container)).toBeNull();
    expect(onHighlight).toHaveBeenLastCalledWith(null);
  });

  it('a pin clears on a document Escape and on a pointerdown outside', () => {
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" {...props} />);
    fireEvent.click(pathFor(container, 'Mid-Range'));
    expect(tooltip(container)).not.toBeNull();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(tooltip(container)).toBeNull();
    fireEvent.click(pathFor(container, 'Mid-Range'));
    fireEvent.pointerDown(document.body);
    expect(tooltip(container)).toBeNull();
  });

  it('describes the zones group with a visible summary paragraph below the court', () => {
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" {...props} />);
    const court = container.querySelector('.axn-court')!;
    expect(court.getAttribute('role')).toBe('group');
    expect(court.getAttribute('aria-label')).toBeTruthy();
    const summary = document.getElementById(court.getAttribute('aria-describedby')!)!;
    expect(summary.tagName).toBe('P');
    expect(summary.textContent).toContain('Mid-Range');
    expect(summary.textContent).not.toMatch(/because|caused|led to|drove/i);
    expect(court.compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('hex marks are tab stops at 50 bins or fewer, pin on Enter and show the tooltip', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_FEW} view="hex" {...props} />);
    const hexes = Array.from(container.querySelectorAll<SVGPathElement>('.viz-hex-layer path.viz-hex'));
    expect(hexes.length).toBeGreaterThan(0);
    expect(hexes.length).toBeLessThanOrEqual(50);
    hexes.forEach((h) => expect(h.getAttribute('role')).toBe('button'));
    fireEvent.keyDown(hexes[0], { key: 'Enter' });
    expect(hexes[0].getAttribute('aria-pressed')).toBe('true');
    expect(tooltip(container)).not.toBeNull();
    fireEvent.keyDown(hexes[0], { key: 'Escape' });
    expect(tooltip(container)).toBeNull();
  });

  it('hex marks above 50 bins are not tab stops, still tap-select, and the table stays focusable', () => {
    const onHighlight = vi.fn();
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_MANY} view="hex" onHighlight={onHighlight} {...props} />);
    const hexes = Array.from(container.querySelectorAll<SVGPathElement>('.viz-hex-layer path.viz-hex'));
    expect(hexes.length).toBeGreaterThan(50);
    hexes.forEach((h) => {
      expect(h.hasAttribute('tabindex')).toBe(false);
      expect(h.hasAttribute('role')).toBe(false);
    });
    expect(container.querySelector('.axn-court')!.getAttribute('role')).toBe('img');
    fireEvent.click(hexes[0]);
    expect(document.querySelector('.axn-hex__readout')!.textContent).not.toContain('Focus or tap a table row or hex');
    const row = document.querySelector<HTMLTableRowElement>('.axn-hex__table tbody tr')!;
    expect(row.getAttribute('tabindex')).toBe('0');
    fireEvent.focus(row);
    expect(row.classList.contains('is-highlighted')).toBe(true);
  });

  it('Escape in the Hex view clears the sticky selection and calls onHighlight(null)', () => {
    const onHighlight = vi.fn();
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_FEW} view="hex" onHighlight={onHighlight} {...props} />);
    fireEvent.click(container.querySelector('path.viz-hex')!);
    fireEvent.keyDown(container.querySelector('.axn-hex__chart')!, { key: 'Escape' });
    expect(document.querySelector('.axn-hex__readout')!.textContent).toContain('Focus or tap a table row or hex');
    expect(onHighlight).toHaveBeenLastCalledWith(null);
  });

  it('keyboard Enter on a hex updates the readout and the outline (WR-02)', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_FEW} view="hex" {...props} />);
    const readout = () => document.querySelector('.axn-hex__readout')!.textContent ?? '';
    fireEvent.keyDown(container.querySelector('path.viz-hex')!, { key: 'Enter' });
    expect(readout()).not.toContain('Focus or tap a table row or hex');
    expect(container.querySelector('path.viz-hex-outline')).not.toBeNull();
    expect(container.querySelector('path.viz-hex--active')).not.toBeNull();
  });

  it('an outside tap clears the pin, the readout and the hex outline together (WR-02)', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_FEW} view="hex" {...props} />);
    fireEvent.click(container.querySelector('path.viz-hex')!);
    expect(container.querySelector('path.viz-hex-outline')).not.toBeNull();
    fireEvent.pointerDown(document.body);
    expect(tooltip(container)).toBeNull();
    expect(container.querySelector('path.viz-hex-outline')).toBeNull();
    expect(document.querySelector('.axn-hex__readout')!.textContent).toContain('Focus or tap a table row or hex');
  });

  it('switching view clears a pinned mark', () => {
    const { container, rerender } = render(<NbaShotChart zones={ZONES} points={HEX_FEW} view="hex" {...props} />);
    fireEvent.click(container.querySelector('path.viz-hex')!);
    expect(tooltip(container)).not.toBeNull();
    rerender(<NbaShotChart zones={ZONES} points={HEX_FEW} view="zones" {...props} />);
    expect(tooltip(container)).toBeNull();
    expect(container.querySelectorAll('[aria-pressed="true"]')).toHaveLength(0);
  });

  it('renders a markup-like name as text in zone labels, summary and tooltip', () => {
    const name = '<img src=x onerror=alert(1)>';
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" name={name} season="2025-26" />);
    fireEvent.click(pathFor(container, 'Mid-Range'));
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('p.viz-comparison-caption')!.textContent).toContain(name);
  });
});

describe('NbaShotChart measured wrapper (WR-01)', () => {
  const pts = [pt(0, 50, true), pt(100, 120, false), pt(-100, 200, true)];

  // Resize harness: only a connected element has a width (like a browser), and only observed elements
  // are notified, so an orphaned observer cannot update the chart.
  const setup = () => {
    const live = new Set<() => void>();
    class RO {
      private fn: () => void;
      constructor(fn: () => void) {
        this.fn = fn;
      }
      observe() {
        live.add(this.fn);
      }
      disconnect() {
        live.delete(this.fn);
      }
    }
    vi.stubGlobal('ResizeObserver', RO);
    const state = { width: 600 };
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(function (this: HTMLElement) {
      return this.isConnected ? state.width : 0;
    });
    const resize = (w: number) => {
      state.width = w;
      act(() => live.forEach((fn) => fn()));
    };
    return { resize };
  };
  const hasDeltaLine = (c: HTMLElement) =>
    labelTexts(c, 'Mid-Range').some((t) => (t.textContent ?? '').includes('vs lg'));

  afterEach(() => vi.unstubAllGlobals());

  it('keeps Zones label tiers reacting to resize after a Zones -> Hex -> Zones round trip', () => {
    const { resize } = setup();
    const { container, rerender } = render(<NbaShotChart zones={ZONES} points={pts} view="zones" {...props} />);
    expect(hasDeltaLine(container)).toBe(true);
    rerender(<NbaShotChart zones={ZONES} points={pts} view="hex" {...props} />);
    rerender(<NbaShotChart zones={ZONES} points={pts} view="zones" {...props} />);
    resize(300);
    expect(hasDeltaLine(container)).toBe(false);
    resize(600);
    expect(hasDeltaLine(container)).toBe(true);
  });

  it('keeps Zones label tiers reacting to resize when the chart mounts in Hex first', () => {
    const { resize } = setup();
    const { container, rerender } = render(<NbaShotChart zones={ZONES} points={pts} view="hex" {...props} />);
    rerender(<NbaShotChart zones={ZONES} points={pts} view="zones" {...props} />);
    resize(300);
    expect(hasDeltaLine(container)).toBe(false);
    resize(600);
    expect(hasDeltaLine(container)).toBe(true);
  });
});
