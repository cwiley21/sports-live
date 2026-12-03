import { useEffect, useRef, type ReactNode } from 'react';
import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, act } from '@testing-library/react';
import { BrowserRouter, MemoryRouter, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as fx from '../dev-fixtures/passRushFixtures';
import { sameParams } from '../components/analytics/public/publicShared';
import { AnalyticsPage } from './AnalyticsPage';

const mocks = vi.hoisted(() => ({
  useMatchupData: vi.fn(),
  useMatchupCoverage: vi.fn(),
  useQbSearch: vi.fn(),
  useNflTeams: vi.fn(),
  usePlayerProfile: vi.fn(),
}));
vi.mock('../hooks/useMatchupData', () => ({
  useMatchupData: mocks.useMatchupData,
  useMatchupCoverage: mocks.useMatchupCoverage,
  useQbSearch: mocks.useQbSearch,
}));
vi.mock('../hooks/useNflAnalytics', () => ({ useNflTeams: mocks.useNflTeams }));
vi.mock('../hooks/usePlayerQueries', () => ({ usePlayerProfile: mocks.usePlayerProfile }));
vi.mock('../hooks/useNflSpatial', () => ({
  useTeamPassRush: vi.fn(),
  usePlayerPassRush: vi.fn(),
  useTeamCoverageRush: vi.fn(),
  usePlayerCoverageRush: vi.fn(),
}));
vi.mock('../components/analytics/league/NflLeagueView', () => ({ NflLeagueView: () => <div>league-view</div> }));
vi.mock('../components/analytics/league/NbaLeagueView', () => ({ NbaLeagueView: () => <div>nba-league</div> }));
vi.mock('../components/analytics/public/NflPublicView', () => ({ NflPublicView: () => <div>slate-view</div> }));
vi.mock('../components/analytics/public/NbaPublicView', () => ({ NbaPublicView: () => <div>nba-view</div> }));
vi.mock('../components/lab/LabTab', () => ({ LabTab: () => <div>lab</div> }));

const side = (resp?: unknown) => ({ resp, isPlaceholderData: false, isError: false, refetch: () => {} });
const TEAMS = [
  { id: '12', abbr: 'KC', name: 'Kansas City Chiefs', color: null, alternate_color: null, logo: null, logo_dark: null },
  { id: '3', abbr: 'BUF', name: 'Buffalo Bills', color: null, alternate_color: null, logo: null, logo_dark: null },
];

/** Records every distinct location the router reports (the first entry is the initial one). */
const seen: string[] = [];
function LocationSpy() {
  const loc = useLocation();
  const last = useRef<string | null>(null);
  useEffect(() => {
    if (last.current !== loc.key) {
      last.current = loc.key;
      seen.push(loc.search);
    }
  }, [loc.key, loc.search]);
  return <output data-testid="loc">{loc.search}</output>;
}

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });
const Shell = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={client()}>
    {children}
    <LocationSpy />
  </QueryClientProvider>
);

const mountMemory = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <Shell>
        <AnalyticsPage />
      </Shell>
    </MemoryRouter>,
  );

const params = () => new URLSearchParams(screen.getByTestId('loc').textContent ?? '');
const flush = () => act(async () => { await Promise.resolve(); });

beforeEach(() => {
  seen.length = 0;
  mocks.useMatchupData.mockReturnValue({ defense: side(fx.fixtureReady), offense: side(fx.fixtureDense) });
  const idle = { resp: undefined, isPlaceholderData: false, isError: false, refetch: () => {} };
  mocks.useMatchupCoverage.mockReturnValue({ defense: { ...idle }, offense: { ...idle } });
  mocks.useQbSearch.mockReturnValue({ results: [], isFetching: false });
  mocks.useNflTeams.mockReturnValue({ data: TEAMS });
  mocks.usePlayerProfile.mockReturnValue({ data: undefined });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('Matchups tab URL stability (711b443 rule)', () => {
  it('picks in the URL: at most one location change, params unchanged', async () => {
    const initial = '?section=matchup&defense=12&offense=3';
    mountMemory(`/analytics${initial}`);
    await flush();
    expect(seen.length - 1).toBeLessThanOrEqual(1);
    expect(sameParams(Object.fromEntries(params()), new URLSearchParams(initial))).toBe(true);
    expect(params().get('section')).toBe('matchup');
  });

  it('reordered keys and no picks settle after at most one replace and stay stable across re-renders', async () => {
    for (const initial of ['?defense=12&section=matchup', '?section=matchup']) {
      cleanup();
      seen.length = 0;
      const view = mountMemory(`/analytics${initial}`);
      await flush();
      for (let i = 0; i < 5; i++) {
        view.rerender(
          <MemoryRouter initialEntries={[`/analytics${initial}`]}>
            <Shell>
              <AnalyticsPage />
            </Shell>
          </MemoryRouter>,
        );
        await flush();
      }
      expect(seen.length - 1).toBeLessThanOrEqual(1);
      // Order-insensitive: same keys and values whatever the order they were written in.
      expect(sameParams(Object.fromEntries(params()), new URLSearchParams(initial))).toBe(true);
    }
  });

  it('replaceState stays well under the Safari limit during mount and a pick', async () => {
    window.history.pushState({}, '', '/analytics?section=matchup');
    const spy = vi.spyOn(window.history, 'replaceState');
    render(
      <BrowserRouter>
        <Shell>
          <AnalyticsPage />
        </Shell>
      </BrowserRouter>,
    );
    await flush();
    fireEvent.change(screen.getByLabelText('Defense'), { target: { value: '12' } });
    await flush();
    expect(spy.mock.calls.length).toBeLessThan(5);
    expect(new URLSearchParams(window.location.search).get('defense')).toBe('12');
    expect(new URLSearchParams(window.location.search).get('section')).toBe('matchup');
  });

  it('other tabs never carry matchup keys, and coming back starts clean', async () => {
    mountMemory('/analytics?section=matchup&defense=12&offense=3&by=qb&qb=5&mseason=2024&mcov=cover-1&mcsn=total');
    await flush();
    const keys = ['defense', 'offense', 'qb', 'by', 'mseason', 'mcov', 'mcsn'];
    fireEvent.click(screen.getByRole('tab', { name: 'League' }));
    await flush();
    expect(params().get('section')).toBe('league');
    for (const k of keys) expect(params().has(k)).toBe(false);
    fireEvent.click(screen.getByRole('tab', { name: 'Matchups' }));
    await flush();
    expect(params().get('section')).toBe('matchup');
    for (const k of keys) expect(params().has(k)).toBe(false);
    fireEvent.change(screen.getByLabelText('Defense'), { target: { value: '12' } });
    await flush();
    expect(params().get('defense')).toBe('12');
    fireEvent.click(screen.getByRole('tab', { name: 'Model slate' }));
    await flush();
    expect(params().get('section')).toBe('slate');
    for (const k of keys) expect(params().has(k)).toBe(false);
  });

  it('section survives every matchup write', async () => {
    mountMemory('/analytics?section=matchup');
    await flush();
    fireEvent.change(screen.getByLabelText('Defense'), { target: { value: '12' } });
    await flush();
    expect(params().get('section')).toBe('matchup');
    fireEvent.change(screen.getByLabelText('Offense'), { target: { value: '3' } });
    await flush();
    expect(params().get('section')).toBe('matchup');
    fireEvent.change(screen.getByLabelText('Season'), { target: { value: '2023' } });
    await flush();
    expect(params().get('section')).toBe('matchup');
    fireEvent.click(screen.getByRole('button', { name: 'QB' }));
    await flush();
    expect(params().get('section')).toBe('matchup');
    expect(params().get('by')).toBe('qb');
    expect(params().get('defense')).toBe('12');
  });
});
