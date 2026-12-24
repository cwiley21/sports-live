import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import LeaguesPage from './LeaguesPage';
import type { StandingsResult } from '../api/standings';

const state: { standings: Record<string, unknown> } = { standings: {} };
const refetch = vi.fn();

vi.mock('../hooks/useStandings', () => ({
  useDefaultSport: () => ({ data: { sport: 'nfl' }, isPending: false }),
  useStandings: () => state.standings,
  useBracket: () => ({ data: undefined, isPending: false, isError: false, isPlaceholderData: false }),
}));

const result = (over: Partial<StandingsResult>): StandingsResult => ({
  sport: 'nfl',
  season: 2026,
  phase: 'in_season',
  chip: 'Regular season',
  diff_label: 'point',
  has_last_ten: false,
  conferences: [],
  updated_at: '2026-12-02T15:00:00Z',
  is_stale: false,
  regular_season_available: true,
  liveSource: null,
  ...over,
});

function ok(data: StandingsResult) {
  state.standings = {
    data,
    isPending: false,
    isError: false,
    isPlaceholderData: false,
    refetch,
  };
}

function renderPage(sport: string) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[`/leagues?sport=${sport}&view=divisions`]}>
        <LeaguesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('LeaguesPage standings notes', () => {
  beforeEach(() => refetch.mockClear());

  it('shows the tiebreaker note for NFL DB standings', () => {
    ok(result({ liveSource: 'db' }));
    renderPage('nfl');
    expect(screen.getByText('Tiebreakers not applied')).toBeTruthy();
  });

  it('shows the updated date for NBA DB standings', () => {
    ok(result({ sport: 'nba', liveSource: 'db' }));
    renderPage('nba');
    expect(screen.getByText('Updated Dec 2, 2026 · Tiebreakers not applied')).toBeTruthy();
  });

  it('has no note for ESPN standings', () => {
    ok(result({ liveSource: null }));
    renderPage('nfl');
    expect(screen.queryByText(/Tiebreakers not applied/)).toBeNull();
    expect(screen.getByText(/^Updated /)).toBeTruthy();
  });

  it('shows the MLB unavailable panel and retries', () => {
    state.standings = { data: undefined, isPending: false, isError: true, refetch };
    renderPage('mlb');
    expect(screen.getByText('MLB standings are unavailable right now.')).toBeTruthy();
    expect(
      screen.getByText(
        'MLB standings come from a live data source that is not reachable right now. Try again later.',
      ),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Retry standings' }));
    expect(refetch).toHaveBeenCalled();
  });

  it('keeps the generic error for NFL', () => {
    state.standings = { data: undefined, isPending: false, isError: true, refetch };
    renderPage('nfl');
    expect(screen.getByText('Standings are unavailable right now.')).toBeTruthy();
    expect(screen.queryByText('MLB standings are unavailable right now.')).toBeNull();
  });
});
