import type { ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import type { GameDetailData, PlayerProp } from '../../api/client';
import { gameInsightsAPI } from '../../api/gameInsights';
import { PropRow } from '../picks/PropRow';
import { GameContextCards } from './GameContextCards';
import { TeamRatingTrajectory } from '../team/TeamRatingTrajectory';

function wrap(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <MemoryRouter>
      <QueryClientProvider client={qc}>{ui}</QueryClientProvider>
    </MemoryRouter>
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('Track 2 Quick Wins UI', () => {
  it('renders opponent defense rank badge and H2H avg in PropRow', async () => {
    vi.spyOn(gameInsightsAPI, 'propsInsights').mockResolvedValue({
      insights: {
        '401003|CeeDee Lamb|player_reception_yds': {
          l5_hits: [1, 0, 1],
          l5_count: 3,
          season_hits: 7,
          season_games: 12,
          opp_abbr: 'PHI',
          opp_rank: 28,
          opp_rank_of: 32,
          opp_avg_allowed: 189.5,
          opp_pos: 'WR',
          h2h_avg: 94.5,
          h2h_games: 4,
        },
      },
    });

    const prop: PlayerProp = {
      id: 1,
      game_id: '401003',
      sport: 'nfl',
      player_id: 'CeeDee Lamb',
      player_name: 'CeeDee Lamb',
      team: 'DAL',
      stat_type: 'player_reception_yds',
      line: 85.5,
    };

    render(wrap(<PropRow sport="nfl" prop={prop} onTap={vi.fn()} />));

    const badge = await screen.findByText(/vs PHI: #28 of 32 allowed/);
    expect(badge.className).toContain('pos');
    expect(screen.getByText('94.5')).toBeTruthy();
    expect(screen.getByText(/\(4g\)/)).toBeTruthy();
  });

  it('renders side-by-side Situational Trends card in GameContextCards', async () => {
    const emptyBucket = { games: 0, ats: { w: 0, l: 0, p: 0, pct: null }, ou: { o: 0, u: 0, p: 0, over_pct: null } };
    const mkSide = (team: string) => ({
      team,
      season_span: '2026',
      games: 10,
      overall: { games: 10, ats: { w: 7, l: 3, p: 0, pct: 70 }, ou: { o: 6, u: 4, p: 0, over_pct: 60 } },
      splits: {
        home: { games: 5, ats: { w: 4, l: 1, p: 0, pct: 80 }, ou: { o: 3, u: 2, p: 0, over_pct: 60 } },
        away: { games: 5, ats: { w: 3, l: 2, p: 0, pct: 60 }, ou: { o: 3, u: 2, p: 0, over_pct: 60 } },
        favorite: emptyBucket,
        underdog: emptyBucket,
        dome: emptyBucket,
        outdoors: { games: 8, ats: { w: 6, l: 2, p: 0, pct: 75 }, ou: { o: 5, u: 3, p: 0, over_pct: 62.5 } },
        rest_edge: { games: 2, ats: { w: 2, l: 0, p: 0, pct: 100 }, ou: { o: 1, u: 1, p: 0, over_pct: 50 } },
        short_rest: emptyBucket,
      },
    });

    vi.spyOn(gameInsightsAPI, 'nflContext').mockResolvedValue({
      venue: {
        roof: 'outdoors',
        surface: 'grass',
        stadium_id: 'PHI00',
        div_game: true,
        home_team: 'PHI',
        away_team: 'DAL',
        home_rest: 10,
        away_rest: 7,
      },
      weather: null,
      odds_history: [],
      odds_summary: null,
      injuries: [],
      h2h: [],
      team_trends: { away: mkSide('DAL'), home: mkSide('PHI') },
    });

    const game = {
      id: '401999',
      homeTeam: { id: '21', abbreviation: 'PHI' },
      awayTeam: { id: '6', abbreviation: 'DAL' },
    } as unknown as GameDetailData;

    render(wrap(<GameContextCards game={game} sport="nfl" />));

    expect(await screen.findByText(/Situational Trends/)).toBeTruthy();
    expect(screen.getByText('DAL (Away)')).toBeTruthy();
    expect(screen.getByText('PHI (Home)')).toBeTruthy();
    expect(screen.getAllByText('7-3').length).toBeGreaterThanOrEqual(2);
  });

  it('renders Weekly Ridge EPA trajectory and hides gracefully when empty', async () => {
    const spy = vi.spyOn(gameInsightsAPI, 'nflTeamRatingTrajectory').mockResolvedValue({
      team: 'PHI',
      season: 2026,
      seasons: [2026],
      points: [
        { week: 1, label: 'W1', pass_off: 0.02, pass_def: -0.02, rush_off: 0.01, rush_def: -0.01, net_epa: 0.03, net_rank: 6, rank_of: 32 },
        { week: 2, label: 'W2', pass_off: 0.04, pass_def: -0.03, rush_off: 0.02, rush_def: -0.02, net_epa: 0.055, net_rank: 3, rank_of: 32 },
      ],
      summary: {
        current_week: 2,
        current_net_epa: 0.055,
        current_rank: 3,
        rank_of: 32,
        compare_week: 1,
        net_delta_4w: 0.025,
        rank_delta_4w: 3,
      },
    });

    render(wrap(<TeamRatingTrajectory teamAbbr="PHI" season={2026} />));
    expect(await screen.findByText('Weekly Ridge EPA · 2026')).toBeTruthy();
    expect(screen.getByText('#3 of 32')).toBeTruthy();

    cleanup();
    spy.mockResolvedValue({ team: 'KC', season: 2026, seasons: [], points: [], summary: null });
    const { container } = render(wrap(<TeamRatingTrajectory teamAbbr="KC" season={2026} />));
    await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
    expect(container.firstChild).toBeNull();
  });
});
