import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import type { GameDetailData } from '../../api/client';

const driveChart = vi.fn((_props: unknown) => <div data-testid="drive-chart" />);
vi.mock('./DriveChart', () => ({ DriveChart: (p: unknown) => driveChart(p) }));
vi.mock('./MyPicksPanel', () => ({ MyPicksPanel: () => null }));
vi.mock('./WinProbPanel', () => ({ WinProbPanel: () => null }));

import { RecapTab } from './RecapTab';

const game = {
  id: '401000001',
  awayTeam: { id: '1', abbreviation: 'BUF', score: 10 },
  homeTeam: { id: '2', abbreviation: 'KC', score: 14 },
  status: { state: 'post' },
  scoringPlays: [],
} as unknown as GameDetailData;

afterEach(() => {
  cleanup();
  driveChart.mockClear();
});

describe('RecapTab drives block', () => {
  it('mounts the Drives block for NFL with polling off', () => {
    render(<RecapTab game={game} sport="nfl" />);
    // DriveChart's own card carries the Drives heading; the tab adds no second one.
    expect(screen.queryByRole('heading', { name: 'Drives' })).toBeNull();
    expect(driveChart).toHaveBeenCalledWith(expect.objectContaining({ gameId: '401000001', isLive: false, scoreLine: 'BUF 10, KC 14' }));
  });

  it('renders no Drives block for other sports', () => {
    render(<RecapTab game={game} sport="mlb" />);
    expect(screen.queryByRole('heading', { name: 'Drives' })).toBeNull();
  });
});
