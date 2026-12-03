import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, cleanup, fireEvent } from '@testing-library/react';
import type { ShotPoint, ShotZone } from '../../api/nbaAnalytics';
import { NbaShotChart } from './NbaShotChart';

// Golden DOM parity baseline for NbaShotChart (phase 27, REG-02). Captured on the code BEFORE the scene registry
// refactor. DOM parity only: pixel parity is a manual check. Never update this snapshot to make a refactor pass.
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

/**
 * Rewrites every distinct id value (in order of first appearance) to id-0, id-1 ... and updates url(#...),
 * href="#..." and aria id-reference attributes to match, so useId output cannot flake a snapshot while real
 * structural changes still fail it.
 */
export function normalizeIds(html: string): string {
  const map = new Map<string, string>();
  for (const m of html.matchAll(/\sid="([^"]*)"/g)) {
    if (!map.has(m[1])) map.set(m[1], `id-${map.size}`);
  }
  const swap = (raw: string) => map.get(raw) ?? raw;
  return html
    .replace(/(\sid=")([^"]*)(")/g, (_m, a: string, v: string, c: string) => a + swap(v) + c)
    .replace(/url\(#([^)]*)\)/g, (_m, v: string) => `url(#${swap(v)})`)
    .replace(/(href="#)([^"]*)(")/g, (_m, a: string, v: string, c: string) => a + swap(v) + c)
    .replace(/(aria-(?:labelledby|describedby)=")([^"]*)(")/g, (_m, a: string, v: string, c: string) =>
      a + v.split(/\s+/).map(swap).join(' ') + c,
    );
}

describe('normalizeIds', () => {
  it('maps ids in order of first appearance and rewrites references', () => {
    const out = normalizeIds(
      '<g id="viz-_r1_"><path clip-path="url(#viz-_r1_)"/></g><use href="#viz-_r2_"/><g id="viz-_r2_"></g>',
    );
    expect(out).toBe('<g id="id-0"><path clip-path="url(#id-0)"/></g><use href="#id-1"/><g id="id-1"></g>');
  });

  it('leaves class names and other attributes untouched', () => {
    const html = '<div class="a b" data-x="1" id="q"></div>';
    expect(normalizeIds(html)).toBe('<div class="a b" data-x="1" id="id-0"></div>');
  });

  it('normalizes equal for different raw ids with the same structure', () => {
    const a = '<g id="x1"><p clip-path="url(#x1)"/></g>';
    const b = '<g id="zzz"><p clip-path="url(#zzz)"/></g>';
    expect(normalizeIds(a)).toBe(normalizeIds(b));
  });

  it('negative control: a structural or class change is not hidden', () => {
    const base = '<g id="x1"><p class="a" clip-path="url(#x1)"/></g>';
    const extra = '<g id="y1"><p class="a" clip-path="url(#y1)"/><i/></g>';
    const cls = '<g id="y1"><p class="b" clip-path="url(#y1)"/></g>';
    expect(normalizeIds(base)).not.toBe(normalizeIds(extra));
    expect(normalizeIds(base)).not.toBe(normalizeIds(cls));
  });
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
const pt = (x: number, y: number, made: boolean): ShotPoint => ({ x, y, made });
const many = (x: number, y: number, n: number, made: number): ShotPoint[] =>
  Array.from({ length: n }, (_, i) => pt(x, y, i < made));

const FOUR_POINTS = [pt(0, 50, true), pt(100, 120, false), pt(-100, 200, true), pt(9000, 9000, true)];
const HEX_POINTS: ShotPoint[] = [...many(0, 0, 25, 15), ...many(0, 150, 3, 1), ...many(230, 0, 4, 2), pt(9000, 9000, true)];

const stubWidth = (px: number) => vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(px);
const snap = (c: HTMLElement) => normalizeIds(c.innerHTML);

describe('NbaShotChart DOM parity baseline: zones', () => {
  it('default width', () => {
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" {...props} />);
    expect(snap(container)).toMatchSnapshot();
  });
  it('312px wide', () => {
    stubWidth(312);
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" {...props} />);
    expect(snap(container)).toMatchSnapshot();
  });
  it('highlightKey Mid-Range', () => {
    const { container } = render(<NbaShotChart zones={ZONES} view="zones" highlightKey="Mid-Range" {...props} />);
    expect(snap(container)).toMatchSnapshot();
  });
  it('every fga 0', () => {
    const { container } = render(
      <NbaShotChart zones={ZONES.map((s) => z(s.zone, 0, 0, null))} view="zones" {...props} />,
    );
    expect(snap(container)).toMatchSnapshot();
  });
});

describe('NbaShotChart DOM parity baseline: points', () => {
  it('four points', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={FOUR_POINTS} view="points" {...props} />);
    expect(snap(container)).toMatchSnapshot();
  });
  it('empty array', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={[]} view="points" {...props} />);
    expect(snap(container)).toMatchSnapshot();
  });
  it('loading (points undefined)', () => {
    const { container } = render(<NbaShotChart zones={ZONES} view="points" {...props} />);
    expect(snap(container)).toMatchSnapshot();
  });
  it('2,500 gate: 3,000 in-court points', () => {
    // Deterministic, inside the half court (tenths of feet): x in [-200, 199], y in [0, 399].
    const points = Array.from({ length: 3000 }, (_, i) => pt((i * 7) % 400 - 200, (i * 13) % 400, i % 3 === 0));
    const { container } = render(<NbaShotChart zones={ZONES} points={points} view="points" {...props} />);
    const label = container.querySelector('.axn-court')!.getAttribute('aria-label');
    expect({
      label,
      circles: container.querySelectorAll('.axn-court circle').length,
    }).toMatchSnapshot();
  });
});

describe('NbaShotChart DOM parity baseline: hex', () => {
  it('HEX_POINTS, root class and court wrapper first', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    const root = container.firstElementChild!;
    expect(root.classList.contains('axn-hex__chart')).toBe(true); // plus viz-figure (28-07) for tooltip positioning
    expect(root.firstElementChild!.matches('div.axn-court')).toBe(true);
    expect(snap(container)).toMatchSnapshot();
  });
  it('hexSizeMax set', () => {
    const { container } = render(
      <NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" hexSizeMax={200} {...props} />,
    );
    expect(snap(container)).toMatchSnapshot();
  });
  it('loading (points undefined)', () => {
    const { container } = render(<NbaShotChart zones={ZONES} view="hex" {...props} />);
    expect(snap(container)).toMatchSnapshot();
  });
  it('empty array', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={[]} view="hex" {...props} />);
    expect(snap(container)).toMatchSnapshot();
  });
  it('focused first table row', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    fireEvent.focus(container.querySelector('.axn-hex__table tbody tr')!);
    expect(snap(container)).toMatchSnapshot();
  });
  it('sticky selection after clicking a hex', () => {
    const { container } = render(<NbaShotChart zones={ZONES} points={HEX_POINTS} view="hex" {...props} />);
    fireEvent.click(container.querySelector('path.viz-hex')!);
    expect(snap(container)).toMatchSnapshot();
  });
});
