import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import type { GameDetailData } from '../../api/client';

const driveChart = vi.fn((_props: unknown) => <div data-testid="drive-chart" />);
vi.mock('./DriveChart', () => ({ DriveChart: (p: unknown) => driveChart(p) }));
vi.mock('./MyPicksPanel', () => ({ MyPicksPanel: () => null }));
vi.mock('../../hooks/useGamesQuery', () => ({ useGamePlays: () => ({ data: { plays: [] } }) }));

import { LiveTab } from './LiveTab';

const game = (state: 'pre' | 'in' | 'post') =>
  ({
    id: '401000001',
    awayTeam: { id: '1', abbreviation: 'BUF', score: 10 },
    homeTeam: { id: '2', abbreviation: 'KC', score: 14 },
    status: { state, period: 2, clock: '5:00' },
    situation: null,
  }) as unknown as GameDetailData;

afterEach(() => {
  cleanup();
  driveChart.mockClear();
});

describe('LiveTab drives block', () => {
  it('mounts the Drives block for NFL and polls only while the game is in progress', () => {
    render(<LiveTab game={game('in')} sport="nfl" />);
    // DriveChart's own card carries the Drives heading; the tab adds no second one.
    expect(screen.queryByRole('heading', { name: 'Drives' })).toBeNull();
    expect(driveChart).toHaveBeenCalledWith(
      expect.objectContaining({ gameId: '401000001', isLive: true, awayAbbr: 'BUF', homeAbbr: 'KC', scoreLine: 'BUF 10, KC 14' }),
    );
  });

  it('does not poll when the game is not in progress', () => {
    render(<LiveTab game={game('post')} sport="nfl" />);
    expect(driveChart).toHaveBeenCalledWith(expect.objectContaining({ isLive: false }));
  });

  it('renders no Drives block for other sports', () => {
    render(<LiveTab game={game('in')} sport="nba" />);
    expect(screen.queryByRole('heading', { name: 'Drives' })).toBeNull();
    expect(driveChart).not.toHaveBeenCalled();
  });
});
