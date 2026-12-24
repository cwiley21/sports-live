import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import type { ShotsBlock, ShotZone } from '../../api/nbaAnalytics';
import { formatDelta, formatValue } from '../analytics/axFormat';
import { sourceLine } from './nbaFormat';

// Behavior pin for the shot profile. Written against the pre-port chart; it must pass unchanged after the
// chart moves onto the viz engine, so it selects chart parts by either the old or the new class name.
const hook = vi.fn();
vi.mock('../../hooks/useNbaAnalytics', () => ({
  useNbaShots: (...a: unknown[]) => hook(...a),
}));

import { NbaShotProfile } from './NbaShotProfile';

const refetch = vi.fn();
let query: { data?: unknown; isPending: boolean; isError: boolean; refetch: () => void };

const z = (zone: string, fga: number, fgm: number, delta: number | null): ShotZone => ({
  zone,
  fga,
  fgm,
  pct: fga ? fgm / fga : 0,
  league_pct: delta === null ? null : 0.4,
  delta,
});

const block = (over: Partial<ShotsBlock> = {}, zones?: ShotZone[]): ShotsBlock => ({
  status: 'usable',
  points_available: true,
  season_only: false,
  zones: zones ?? [
    z('Restricted Area', 120, 78, 0.04),
    z('In The Paint (Non-RA)', 60, 24, -0.02),
    z('Mid-Range', 100, 45, 0.05),
    z('Left Corner 3', 30, 12, 0.01),
    z('Right Corner 3', 25, 9, null),
    z('Above the Break 3', 90, 33, 0.03),
    z('Backcourt', 1, 0, null),
  ],
  ...over,
});

/** A block whose attempts sum to exactly `total`. */
const withTotal = (total: number): ShotsBlock => block({}, [z('Restricted Area', total - 10, 10, 0.02), z('Mid-Range', 10, 4, 0.01)]);

type Props = Parameters<typeof NbaShotProfile>[0];
const view = (over: Partial<Props> = {}) => (
  <NbaShotProfile
    shots={block()}
    entity="player"
    name="Test Player"
    season="2025-26"
    espnId="123"
    seasonYear={2026}
    seasonType="REG"
    {...over}
  />
);

const chartZonePaths = (c: HTMLElement) =>
  Array.from(c.querySelectorAll<SVGPathElement>('.axn-court path.axn-court__zone, .axn-court path.viz-zone'));
const highlightedPaths = (c: HTMLElement) => c.querySelectorAll('.axn-court path.is-highlighted');
const rows = (c: HTMLElement) => Array.from(c.querySelectorAll<HTMLTableRowElement>('tbody tr'));
const live = (c: HTMLElement) => c.querySelector('[aria-live="polite"]') as HTMLElement;
const chooseButton = (name: string) => screen.getByRole('button', { name });

beforeEach(() => {
  hook.mockReset();
  refetch.mockReset();
  query = { data: undefined, isPending: false, isError: false, refetch };
  hook.mockImplementation(() => query);
});
afterEach(cleanup);

describe('NbaShotProfile', () => {
  it('render guard: nothing for null shots, unusable status or no attempted zone', () => {
    for (const shots of [
      null,
      block({ status: 'insufficient' }),
      block({}, [z('Mid-Range', 0, 0, null), z('Backcourt', 0, 0, null)]),
    ]) {
      const { container, unmount } = render(view({ shots }));
      expect(container.firstChild).toBeNull();
      unmount();
    }
  });

  it('names ESPN as the source of ESPN shots', () => {
    render(view({ shots: block({ source: 'espn' }) }));
    expect(screen.getByText(/^Source: ESPN play-by-play/)).toBeTruthy();
  });

  it('heading, source line and table chrome', () => {
    const { container } = render(view({ takeaway: 'Takeaway text.' }));
    expect(screen.getByRole('heading', { level: 2, name: 'Shot profile' })).toBeTruthy();
    expect(screen.getByText(sourceLine('nba_stats'))).toBeTruthy();
    expect(screen.getByText('Takeaway text.')).toBeTruthy();
    const caption = container.querySelector('caption') as HTMLElement;
    expect(caption.textContent).toBe('Shooting by zone, Test Player, 2025-26');
    expect(caption.classList.contains('ax-sr-only')).toBe(true);
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Zone',
      'FG%',
      'League',
      'vs league',
      'Shots',
    ]);
    expect(screen.getByText('Swipe sideways to see all columns.')).toBeTruthy();
    expect(rows(container)).toHaveLength(7);
  });

  it('player takeaway fallback names the best zone', () => {
    render(view());
    const best = z('Mid-Range', 100, 45, 0.05);
    expect(
      screen.getByText(
        `Best shooting zone: Mid-Range, ${formatValue(best.pct, 'rate')} (${formatDelta(0.05, 'rate')} vs league).`,
      ),
    ).toBeTruthy();
  });

  it('takeaway fallback drops the parenthesis when delta is null', () => {
    const noDelta = block({}, [z('Mid-Range', 40, 16, null), z('Restricted Area', 10, 6, null)]);
    const { container } = render(view({ shots: noDelta }));
    const p = container.querySelector('.ax-takeaway') as HTMLElement;
    expect(p.textContent).toBe(`Best shooting zone: Mid-Range, ${formatValue(0.4, 'rate')}.`);
  });

  it('team entity without a takeaway shows no takeaway paragraph', () => {
    const { container } = render(view({ entity: 'team', espnId: undefined }));
    expect(container.querySelector('.ax-takeaway')).toBeNull();
  });

  it('toggle shows for a player with points and at most 2500 attempts', () => {
    render(view({ shots: withTotal(2500) }));
    const group = screen.getByRole('group', { name: 'Shot view' });
    expect(group).toBeTruthy();
    expect(chooseButton('Zones').getAttribute('aria-pressed')).toBe('true');
    expect(chooseButton('Makes and misses').getAttribute('aria-pressed')).toBe('false');
  });

  const hiddenCases: [string, Partial<Props>][] = [
    ['a team', { entity: 'team' }],
    ['no espnId', { espnId: undefined }],
    ['points_available false', { shots: block({ points_available: false }) }],
    ['2501 attempts', { shots: withTotal(2501) }],
  ];
  it.each(hiddenCases)('toggle is hidden for %s', (_label, over) => {
    render(view(over));
    expect(screen.queryByRole('group', { name: 'Shot view' })).toBeNull();
  });

  it('lazy request: the points query is enabled only after Makes and misses is chosen', () => {
    render(view());
    const enabledArg = () => hook.mock.calls[hook.mock.calls.length - 1][3];
    expect(enabledArg()).toBe(false);
    fireEvent.click(chooseButton('Makes and misses'));
    expect(enabledArg()).toBe(true);
    fireEvent.click(chooseButton('Zones'));
    expect(enabledArg()).toBe(true);
  });

  it('loading status while the points query is pending', () => {
    query = { data: undefined, isPending: true, isError: false, refetch };
    render(view());
    expect(screen.queryByText('Loading makes and misses')).toBeNull();
    fireEvent.click(chooseButton('Makes and misses'));
    const note = screen.getByText('Loading makes and misses');
    expect(note.getAttribute('role')).toBe('status');
  });

  it('error status falls back to zones and a second click refetches', () => {
    query = { data: undefined, isPending: false, isError: true, refetch };
    render(view());
    fireEvent.click(chooseButton('Makes and misses'));
    const note = screen.getByText('Could not load makes and misses. Check your connection and try again.');
    expect(note.getAttribute('role')).toBe('status');
    expect(screen.getByRole('group', { name: /^Shot chart by zone/ }).getAttribute('aria-label')).toMatch(/^Shot chart by zone/);
    expect(refetch).toHaveBeenCalledTimes(1);
    fireEvent.click(chooseButton('Makes and misses'));
    expect(refetch).toHaveBeenCalledTimes(2);
  });

  it('three segments in order: Zones, Makes and misses, Hex', () => {
    render(view());
    const group = screen.getByRole('group', { name: 'Shot view' });
    const names = Array.from(group.querySelectorAll('button')).map((b) => b.textContent);
    expect(names).toEqual(['Zones', 'Makes and misses', 'Hex']);
    expect(chooseButton('Zones').getAttribute('aria-pressed')).toBe('true');
    expect(chooseButton('Hex').getAttribute('aria-pressed')).toBe('false');
  });

  it('Makes and misses then Hex share one enabled points request', () => {
    render(view());
    fireEvent.click(chooseButton('Makes and misses'));
    fireEvent.click(chooseButton('Hex'));
    const last = hook.mock.calls[hook.mock.calls.length - 1];
    expect(last[3]).toBe(true);
    // Same args (espn id, params) for both views, so the query key and the single fetch are shared.
    const enabledCalls = hook.mock.calls.filter((c) => c[3] === true);
    for (const c of enabledCalls) expect(c.slice(0, 3)).toEqual(last.slice(0, 3));
  });

  it('Hex pending shows Loading shot hexes', () => {
    query = { data: undefined, isPending: true, isError: false, refetch };
    render(view());
    fireEvent.click(chooseButton('Hex'));
    expect(screen.getByText('Loading shot hexes').getAttribute('role')).toBe('status');
    expect(screen.queryByText('Loading makes and misses')).toBeNull();
  });

  it('Hex non-422 error shows the hex copy on Zones and a second click refetches', () => {
    query = { data: undefined, isPending: false, isError: true, error: { response: { status: 500 } }, refetch } as typeof query;
    render(view());
    fireEvent.click(chooseButton('Hex'));
    expect(screen.getByText('Could not load the hex view. Check your connection and try again.')).toBeTruthy();
    expect(screen.getByRole('group', { name: /^Shot chart by zone/ }).getAttribute('aria-label')).toMatch(/^Shot chart by zone/);
    expect(refetch).toHaveBeenCalledTimes(1);
    fireEvent.click(chooseButton('Hex'));
    expect(refetch).toHaveBeenCalledTimes(2);
  });

  it('422 hides only the Hex segment with no text; Points keeps its error copy', () => {
    query = { data: undefined, isPending: false, isError: true, error: { response: { status: 422 } }, refetch } as typeof query;
    render(view());
    fireEvent.click(chooseButton('Makes and misses'));
    expect(screen.queryByRole('button', { name: 'Hex' })).toBeNull();
    expect(screen.queryByText(/hex view/i)).toBeNull();
    expect(screen.getByText('Could not load makes and misses. Check your connection and try again.')).toBeTruthy();
    expect(screen.getByRole('group', { name: /^Shot chart by zone/ }).getAttribute('aria-label')).toMatch(/^Shot chart by zone/);
  });

  it('422 reached through Hex shows no hex text', () => {
    const failed = { data: undefined, isPending: false, isError: true, error: { response: { status: 422 } }, refetch };
    const idle = { data: undefined, isPending: false, isError: false, refetch };
    // Like the real hook: no error until the request is enabled.
    hook.mockImplementation((...a: unknown[]) => (a[3] ? failed : idle));
    render(view());
    fireEvent.click(chooseButton('Hex'));
    expect(screen.queryByRole('button', { name: 'Hex' })).toBeNull();
    expect(screen.queryByText(/hex view/i)).toBeNull();
    expect(screen.queryByText(/Could not load/)).toBeNull();
  });

  it('switching view clears the highlight', () => {
    const { container } = render(view());
    fireEvent.mouseEnter(rows(container)[2]);
    expect(highlightedPaths(container)).toHaveLength(1);
    fireEvent.click(chooseButton('Hex'));
    expect(rows(container).some((r) => r.classList.contains('is-highlighted'))).toBe(false);
  });

  it('live region announces the view only after the first points selection', () => {
    query = {
      data: { points: [{ x: 0, y: 0, made: true }, { x: 100, y: 100, made: false }] },
      isPending: false,
      isError: false,
      refetch,
    };
    const { container } = render(view());
    const region = live(container);
    expect(region.classList.contains('ax-sr-only')).toBe(true);
    expect(region.textContent).toBe('');
    fireEvent.click(chooseButton('Makes and misses'));
    expect(live(container).textContent).toBe('Showing makes and misses');
    expect(screen.getByRole('img').getAttribute('aria-label')).toMatch(/^Makes and misses shot chart/);
    fireEvent.click(chooseButton('Zones'));
    expect(live(container).textContent).toBe('Showing zones');
  });

  it('table row hover and focus highlight the matching chart zone', () => {
    const { container } = render(view());
    const trs = rows(container);
    trs.forEach((tr) => expect(tr.getAttribute('tabindex')).toBe('0'));
    expect(highlightedPaths(container)).toHaveLength(0);

    fireEvent.mouseEnter(trs[2]);
    expect(highlightedPaths(container)).toHaveLength(1);
    expect(trs[2].classList.contains('is-highlighted')).toBe(true);
    fireEvent.mouseLeave(trs[2]);
    expect(highlightedPaths(container)).toHaveLength(0);

    fireEvent.focus(trs[0]);
    expect(highlightedPaths(container)).toHaveLength(1);
    fireEvent.blur(trs[0]);
    expect(highlightedPaths(container)).toHaveLength(0);
  });

  it('chart zone hover highlights the matching table row', () => {
    const { container } = render(view());
    const paths = chartZonePaths(container);
    expect(paths.length).toBe(6);
    fireEvent.mouseEnter(paths[2]);
    const lit = rows(container).filter((r) => r.classList.contains('is-highlighted'));
    expect(lit).toHaveLength(1);
    expect(lit[0].querySelector('th')!.textContent).toBe('Mid-Range');
    fireEvent.mouseLeave(chartZonePaths(container).find((p) => p.classList.contains('is-highlighted')) ?? paths[2]);
    expect(rows(container).some((r) => r.classList.contains('is-highlighted'))).toBe(false);
  });

  it('links the takeaway to the section as its description', () => {
    const { container } = render(view({ takeaway: 'Takeaway text.' }));
    const section = container.querySelector('section')!;
    expect(section.getAttribute('aria-labelledby')).toBeTruthy();
    const target = document.getElementById(section.getAttribute('aria-describedby')!)!;
    expect(target.classList.contains('ax-takeaway')).toBe(true);
    expect(target.textContent).toBe('Takeaway text.');
  });

  it('Escape on a focused table row clears the highlight', () => {
    const { container } = render(view());
    const trs = rows(container);
    fireEvent.focus(trs[1]);
    // Precondition: the row and the chart zone are highlighted.
    expect(trs[1].classList.contains('is-highlighted')).toBe(true);
    expect(highlightedPaths(container)).toHaveLength(1);
    fireEvent.keyDown(trs[1], { key: 'Escape' });
    expect(rows(container).some((r) => r.classList.contains('is-highlighted'))).toBe(false);
    expect(highlightedPaths(container)).toHaveLength(0);
  });
});
