import { describe, it, expect, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { CoverageMetrics } from './CoverageMetrics';
import type { CoveragePanel } from '../passRush/coverageModel';

afterEach(cleanup);

const panel = (over: Partial<CoveragePanel> = {}): CoveragePanel => ({
  key: '4',
  notCharted: false,
  notChartedText: null,
  titleText: '4 rushers',
  countLine: '7 in coverage',
  rate: 0.65,
  rateText: '65.0%',
  attempts: 100,
  completions: 65,
  attemptsText: '65 of 100 attempts',
  sacks: 5,
  sacksText: '5 sacks · 4.0% of dropbacks',
  interceptions: 2,
  interceptionsText: '2 interceptions · 1.6% of dropbacks',
  dropbacks: 125,
  leagueRate: 0.61,
  leagueRateText: '61.0%',
  vsLeague: '▲ +4.0 pts vs league',
  epaText: 'EPA/dropback +0.10',
  small: false,
  ...over,
});

describe('CoverageMetrics', () => {
  it('orders the rows', () => {
    const { container } = render(<CoverageMetrics panel={panel()} />);
    const labels = Array.from(container.querySelectorAll('dt')).map((d) => d.textContent);
    expect(labels).toEqual([
      'Completion %', 'Sacks', 'Interceptions', 'Dropbacks', 'League', 'vs league', 'EPA per dropback',
    ]);
  });
  it('shows em dash plus sr-only text for nulls, never 0', () => {
    const { container } = render(
      <CoverageMetrics panel={panel({ rateText: null, attemptsText: null, leagueRateText: null, vsLeague: null, sacks: null, sacksText: null })} />,
    );
    expect(container.querySelectorAll('.ax-sr-only').length).toBeGreaterThanOrEqual(4);
    expect(container.textContent).toContain('—');
    expect(container.textContent).not.toMatch(/(^|\s)0%/);
  });
  it('vs league has an arrow and signed points without sign colour classes', () => {
    render(<CoverageMetrics panel={panel()} />);
    const el = screen.getByText('▲ +4.0 pts vs league');
    expect(el.className).not.toMatch(/above|below|green|red/);
    expect(/^[▲▼] [+-]/.test(el.textContent ?? '')).toBe(true);
  });
  it('marks small samples', () => {
    const { container, rerender } = render(<CoverageMetrics panel={panel({ small: true })} />);
    expect(screen.getByText('Small sample')).toBeTruthy();
    expect(container.querySelector('.ax-pr-card--small')).toBeTruthy();
    expect(container.querySelector('.ax-pr-small')).toBeTruthy();
    rerender(<CoverageMetrics panel={panel()} />);
    expect(screen.queryByText('Small sample')).toBeNull();
    expect(container.querySelector('.ax-pr-card--small')).toBeNull();
    expect(container.querySelector('.ax-pr-small')).toBeNull();
  });
  it('omits EPA when null', () => {
    render(<CoverageMetrics panel={panel({ epaText: null })} />);
    expect(screen.queryByText('EPA per dropback')).toBeNull();
  });
  it('shows not charted for an uncharted panel', () => {
    const { container } = render(
      <CoverageMetrics
        panel={panel({
          notCharted: true, notChartedText: 'not charted', rateText: null, attemptsText: null, sacks: null,
          sacksText: null, interceptions: null, interceptionsText: null, dropbacks: null, leagueRateText: null,
          vsLeague: null, epaText: null,
        })}
      />,
    );
    expect(screen.getAllByText('not charted')).toHaveLength(4);
    expect(container.textContent).not.toMatch(/\b0\b/);
  });
});
