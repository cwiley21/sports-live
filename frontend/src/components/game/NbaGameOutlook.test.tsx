import { describe, it, expect, afterEach, vi, beforeEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import type { NbaOutlookResponse } from '../../api/nbaAnalytics';
import type { Team } from '../../api/client';

const hook = vi.fn();
vi.mock('../../hooks/useNbaAnalytics', () => ({ useNbaOutlook: (...a: unknown[]) => hook(...a) }));

import { NbaGameOutlook } from './NbaGameOutlook';

const team = (abbreviation: string, color: string): Team => ({
  id: abbreviation, name: abbreviation, abbreviation, score: 0, logo: `https://x/${abbreviation}.png`, color,
});
const side = (abbr: string, off: number, def: number) => ({
  team_id: abbr, abbr, off_rating_raw: off + 1, def_rating_raw: def - 1, net_rating_raw: off - def + 2,
  off_rating_adj: off, def_rating_adj: def, net_rating_adj: off - def, pace: 99.4, games: 24,
});
const full: NbaOutlookResponse = {
  adjusted: { n_games: 310, cutoff: '2026-12-10', away: side('SA', 117.2, 110.1), home: side('BOS', 118.9, 112.4) },
  projection: { possessions: 99.1, home_pts: 113.4, away_pts: 110.2, margin_home: 3.2, total: 223.6,
    margin_lo: -6.1, margin_hi: 12.5, total_lo: 210.4, total_hi: 236.8 },
  market: { total_line: 214.5, p_home_no_vig: 0.452, source: 'DraftKings', fetched_at: null },
} as NbaOutlookResponse;
const ok = (data: NbaOutlookResponse | null) => ({
  data, isPending: false, isPlaceholderData: false, isError: false, isFetching: false, refetch: vi.fn(),
});

beforeEach(() => hook.mockReset());
afterEach(cleanup);

describe('NbaGameOutlook (NFL-style card)', () => {
  it('renders the lower-third header with both team logos', () => {
    hook.mockReturnValue(ok(full));
    render(<NbaGameOutlook gameId="401" awayTeam={team('SA', '#c4ced4')} homeTeam={team('BOS', '#007a33')} />);
    expect(screen.getByRole('heading', { level: 2, name: 'Matchup outlook' })).toBeTruthy();
    expect(screen.getByText('SA at BOS')).toBeTruthy();
    expect(screen.getAllByRole('img').length).toBe(2);
  });

  it('shows projection tiles with market comparisons', () => {
    hook.mockReturnValue(ok(full));
    render(<NbaGameOutlook gameId="401" awayTeam={team('SA', '#000')} homeTeam={team('BOS', '#007a33')} />);
    expect(screen.getByText('BOS -3.2')).toBeTruthy();
    expect(screen.getByText('223.6 points')).toBeTruthy();
    expect(screen.getByText('Market total 214.5 (+9.1 vs market)')).toBeTruthy();
    expect(screen.getByText('45.2%')).toBeTruthy();
    expect(screen.getByText(/DraftKings moneyline, vig removed/)).toBeTruthy();
  });

  it('shows adjusted-vs-raw tables for both teams', () => {
    hook.mockReturnValue(ok(full));
    render(<NbaGameOutlook gameId="401" />);
    expect(screen.getAllByRole('table').length).toBe(2);
    expect(screen.getByText('Adjusted vs raw')).toBeTruthy();
    expect(screen.getAllByText('117.2').length).toBe(1);
  });

  it('keeps the explicit unavailable texts when parts are missing', () => {
    hook.mockReturnValue(ok({ adjusted: null, projection: null, market: null } as unknown as NbaOutlookResponse));
    render(<NbaGameOutlook gameId="401" />);
    expect(screen.getByText('Projection unavailable')).toBeTruthy();
    expect(screen.getByText('Adjusted ratings unavailable')).toBeTruthy();
  });

  it('says market odds are unavailable when there is no market', () => {
    hook.mockReturnValue(ok({ ...full, market: null }));
    render(<NbaGameOutlook gameId="401" />);
    expect(screen.getByText('Market total unavailable')).toBeTruthy();
    expect(screen.getByText('Market odds unavailable')).toBeTruthy();
  });
});
