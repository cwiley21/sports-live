import { describe, it, expect, afterEach, vi, beforeEach } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import type { DriveChartResponse } from '../../api/nflAnalytics';
import { driveFixtureFor, liveDriveFixture } from '../../dev-fixtures/fieldViewFixtures';

const hook = vi.fn();
vi.mock('../../hooks/useNflSpatial', () => ({ useGameDrives: (...a: unknown[]) => hook(...a) }));

import { DriveChart } from './DriveChart';

const ok = (data: DriveChartResponse, extra = {}) => ({ data, isLoading: false, isError: false, refetch: vi.fn(), ...extra });
const dense = () => {
  const d = driveFixtureFor('dense');
  d.drives[0].plays = [
    { seq: 1, play_type: 'Pass', yards: 20, start_yardline_100: 75, down: 1, distance: 10, qtr: 1, is_penalty: false, is_turnover: false, scoring_play: false },
    { seq: 2, play_type: 'Rush', yards: 5, start_yardline_100: 55, down: 1, distance: 10, qtr: 1, is_penalty: false, is_turnover: false, scoring_play: false },
    { seq: 3, play_type: 'Penalty', yards: -5, start_yardline_100: 50, down: 2, distance: 5, qtr: 1, is_penalty: true, is_turnover: false, scoring_play: false },
    { seq: 4, play_type: 'Pass', yards: 55, start_yardline_100: 55, down: 3, distance: 10, qtr: 1, is_penalty: false, is_turnover: false, scoring_play: true },
  ];
  return d;
};
const renderChart = (props = {}) => render(<DriveChart gameId="401000001" isLive={false} awayAbbr="BUF" homeAbbr="KC" {...props} />);

beforeEach(() => hook.mockReset());
afterEach(cleanup);

describe('DriveChart strip summaries', () => {
  it('each strip describes itself by a visible P with the drive sentence', () => {
    hook.mockReturnValue(ok(dense()));
    const { container } = renderChart();
    const svgs = Array.from(container.querySelectorAll('li.dc-row svg[aria-describedby]'));
    expect(svgs.length).toBe(8);
    const ids = new Set<string>();
    svgs.forEach((svg, i) => {
      const id = svg.getAttribute('aria-describedby')!;
      ids.add(id);
      const p = container.querySelector(`[id="${id}"]`) as HTMLElement;
      expect(p.tagName).toBe('P');
      expect(p.textContent).toMatch(/started at .*ended at/);
      expect(p.textContent ?? '').not.toMatch(/causes|caused|because|forces|leads to/i);
      expect(svg.closest('li')!.contains(p)).toBe(true);
      expect(svg.getAttribute('aria-labelledby')).toBeTruthy();
      expect(i).toBeGreaterThanOrEqual(0);
    });
    expect(ids.size).toBe(8);
  });

  it('Escape closes the open detail, rows stay buttons, plays list is complete', () => {
    hook.mockReturnValue(ok(dense()));
    const { container } = renderChart();
    const btn = screen.getAllByRole('button').find((b) => b.textContent?.includes('Touchdown'))!;
    fireEvent.click(btn);
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    expect(container.querySelectorAll('ol.dc-plays li').length).toBe(4);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    expect(container.querySelector('ol.dc-plays')).toBeNull();
  });
});

describe('DriveChart', () => {
  it('renders one button per drive under away then home lanes with a count header', () => {
    hook.mockReturnValue(ok(dense()));
    const { container } = renderChart();
    expect(screen.getByText('8 drives')).toBeTruthy();
    expect(screen.getAllByRole('button').length).toBe(8);
    const heads = Array.from(container.querySelectorAll('.dc-lane-title')).map((h) => h.textContent);
    expect(heads).toEqual(['BUF', 'KC']);
    expect(screen.getAllByText('KC · Q1 · 10:00').length).toBeGreaterThan(0);
  });

  it('draws a 16 px bar from the real yard lines with a glyph and words', () => {
    hook.mockReturnValue(ok(dense()));
    const { container } = renderChart();
    const first = Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('Touchdown'))!;
    const rect = first.querySelector('.dc-bar rect')!;
    const svg = first.querySelector('svg')!;
    const vbW = Number(svg.getAttribute('viewBox')!.split(' ')[2]);
    expect(vbW).toBe(1220);
    const scale = 312 / vbW;
    expect(Math.abs(Number(rect.getAttribute('height')) * scale - 16)).toBeLessThan(0.5);
    // KC drive 1: start 75 to end 0 is a 75 yd bar
    expect(Math.abs(Number(rect.getAttribute('width')) * scale - 75 * 2.557)).toBeLessThan(1);
    expect(first.querySelector('.dc-glyph')!.textContent).toBe('TD');
    expect(first.querySelector('.dc-result')!.textContent).toContain('Touchdown');
  });

  it('classifies Opp touchdown and Missed field goal', () => {
    hook.mockReturnValue(ok(dense()));
    const { container } = renderChart();
    expect(Array.from(container.querySelectorAll('.dc-result')).some((r) => r.textContent?.includes('Turnover, returned for TD'))).toBe(true);
    cleanup();
    hook.mockReturnValue(ok(driveFixtureFor('sparse')));
    renderChart();
    expect(Array.from(document.querySelectorAll('.dc-result')).some((r) => r.textContent?.includes('No score'))).toBe(true);
  });

  it('expands by click, Enter and Space; one open at a time; Escape and game change collapse', () => {
    hook.mockReturnValue(ok(dense()));
    const { container, rerender } = renderChart();
    const btns = () => Array.from(container.querySelectorAll('button'));
    // buttons are ordered by lane: away (BUF) first, so find the KC drive 1 button by its label
    const kc1 = () => btns().find((b) => b.textContent?.includes('Touchdown'))!;
    fireEvent.click(kc1());
    expect(kc1().getAttribute('aria-expanded')).toBe('true');
    const detail = container.querySelector('.dc-detail')!;
    expect(detail.querySelectorAll('[data-kind="pass"]').length).toBe(2);
    expect(detail.querySelectorAll('[data-kind="run"]').length).toBe(1);
    expect(detail.querySelectorAll('[data-kind="penalty"]').length).toBe(1);
    expect(detail.textContent).toContain('1st & 10 · Pass · +20 yds');
    expect(detail.textContent).toContain('Score');

    const other = btns().find((b) => b !== kc1())!;
    fireEvent.keyDown(other, { key: 'Enter' });
    expect(kc1().getAttribute('aria-expanded')).toBe('false');
    expect(other.getAttribute('aria-expanded')).toBe('true');
    expect(container.querySelectorAll('.dc-detail').length).toBe(1);
    fireEvent.keyDown(other, { key: ' ' });
    expect(other.getAttribute('aria-expanded')).toBe('false');
    fireEvent.keyDown(other, { key: ' ' });
    expect(other.getAttribute('aria-expanded')).toBe('true');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(other.getAttribute('aria-expanded')).toBe('false');

    fireEvent.click(kc1());
    expect(kc1().getAttribute('aria-expanded')).toBe('true');
    rerender(<DriveChart gameId="401000002" isLive={false} />);
    expect(container.querySelectorAll('.dc-detail').length).toBe(0);
  });

  it('shows a text row for a drive with a null yard line and no bar', () => {
    hook.mockReturnValue(ok(driveFixtureFor('sparse')));
    const { container } = renderChart();
    expect(screen.getByText('Drive 2: start or end yard line not charted.')).toBeTruthy();
    expect(container.querySelectorAll('.dc-bar').length).toBe(2);
    expect(container.querySelectorAll('button').length).toBe(2);
  });

  it('live chip and caveat only when live; passes isLive to the hook', () => {
    hook.mockReturnValue(ok(liveDriveFixture()));
    renderChart({ isLive: true });
    expect(hook).toHaveBeenCalledWith('401000001', true);
    expect(screen.getByText('Live')).toBeTruthy();
    expect(screen.getByText('Live drives come from ESPN play-by-play and are not yet checked against a live game.')).toBeTruthy();
    cleanup();
    hook.mockReturnValue(ok(dense()));
    renderChart();
    expect(hook).toHaveBeenLastCalledWith('401000001', false);
    expect(screen.queryByText('Live')).toBeNull();
    expect(screen.queryByText(/not yet checked/)).toBeNull();
  });

  it('loading, error and empty states', () => {
    hook.mockReturnValue({ data: undefined, isLoading: true, isError: false, refetch: vi.fn() });
    renderChart();
    expect(screen.getByText('Loading drives')).toBeTruthy();
    cleanup();
    const refetch = vi.fn();
    hook.mockReturnValue({ data: undefined, isLoading: false, isError: true, refetch });
    renderChart();
    expect(screen.getByRole('alert').textContent).toContain("Drives didn't load.");
    fireEvent.click(screen.getByRole('button', { name: 'Retry drives' }));
    expect(refetch).toHaveBeenCalled();
    cleanup();
    hook.mockReturnValue(ok({ ...liveDriveFixture(), drives: [] }));
    renderChart({ isLive: true });
    expect(screen.getByText('No drives yet.')).toBeTruthy();
    expect(screen.getByText('Drives appear as the game is played.')).toBeTruthy();
    cleanup();
    hook.mockReturnValue(ok(driveFixtureFor('empty')));
    renderChart();
    expect(screen.getByText('No drive data for this game.')).toBeTruthy();
  });

  it('layout: 312 px svg, min-width 0, block rows, no overflow-x, no motion', () => {
    const css = readFileSync(join(__dirname, 'DriveChart.css'), 'utf-8');
    expect(css).toMatch(/\.dc-strip svg[^{]*\{[^}]*width:\s*312px;[^}]*max-width:\s*100%/);
    expect(css).toMatch(/\.dc-strip\s*\{[^}]*min-width:\s*0/);
    expect(css).toMatch(/\.dc-row\s*\{[^}]*display:\s*block/);
    expect(css).toMatch(/\.dc-row-btn\s*\{[^}]*min-height:\s*44px/);
    const overflow = css.match(/overflow-x:\s*[^;]+/g) ?? [];
    expect(overflow.every((o) => /visible|hidden/.test(o))).toBe(true);
    expect(css).not.toMatch(/transition|animation/);
    hook.mockReturnValue(ok(dense()));
    const { container } = renderChart();
    expect(container.querySelector('svg')!.getAttribute('viewBox')).toMatch(/^0 0 1220 140(\.0+\d*)?$/);
  });
});
