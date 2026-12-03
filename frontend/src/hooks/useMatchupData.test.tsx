import type { ReactNode } from 'react';
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { renderHook, act, waitFor, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

const search = vi.hoisted(() => vi.fn());
vi.mock('../api/client', () => ({ playersAPI: { search } }));

import { useQbSearch } from './useMatchupData';

const hit = (id: string, pos: string) => ({
  espn_id: id,
  sport: 'nfl',
  name: `P${id}`,
  position_abbr: pos,
  current_team_abbr: 'KC',
  headshot_url: null,
});

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
);

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  search.mockResolvedValue([hit('1', 'QB'), hit('2', 'WR'), hit('3', 'QB')]);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe('useQbSearch', () => {
  it('WR-06: a common surname with mostly non-QBs still finds the QB (server limit honored)', async () => {
    const all = [
      ...Array.from({ length: 35 }, (_, i) => hit(`w${i}`, 'WR')),
      hit('qb1', 'QB'),
      ...Array.from({ length: 14 }, (_, i) => hit(`r${i}`, 'RB')),
    ];
    // The mock behaves like the server: it returns only the first `limit` rows.
    search.mockImplementation(async (_q: string, _s: string, limit: number) => all.slice(0, limit));
    const { result } = renderHook(() => useQbSearch('smith'), { wrapper });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    await waitFor(() => expect(result.current.results.map((h) => h.espn_id)).toEqual(['qb1']));
    // With the old limit of 25 the QB (row 36) would have been cut off.
    expect(all.slice(0, 25).some((h) => h.position_abbr === 'QB')).toBe(false);
  });

  it('does not call the API under 2 characters', async () => {
    const { result } = renderHook(() => useQbSearch('m'), { wrapper });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(600);
    });
    expect(search).not.toHaveBeenCalled();
    expect(result.current.results).toEqual([]);
  });

  it('debounces, queries nfl with the maximum limit (50) and keeps quarterbacks only', async () => {
    const { result, rerender } = renderHook(({ q }) => useQbSearch(q), {
      wrapper,
      initialProps: { q: '' },
    });
    rerender({ q: 'ma' });
    rerender({ q: 'mah' });
    expect(search).not.toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    await waitFor(() => expect(result.current.results.length).toBe(2));
    expect(search).toHaveBeenCalledTimes(1);
    expect(search).toHaveBeenCalledWith('mah', 'nfl', 50);
    expect(result.current.results.map((h) => h.position_abbr)).toEqual(['QB', 'QB']);
  });
});

describe('useMatchupCoverage', () => {
  it('routes each side to the right coverage endpoint and leaves the unused one disabled', async () => {
    const { useMatchupCoverage } = await import('./useMatchupData');
    const { coverageFixtureFor } = await import('../dev-fixtures/coverageFixtures');
    const calls: string[] = [];
    const api = await import('../api/nflAnalytics');
    const team = vi.spyOn(api.nflAnalyticsAPI, 'teamCoveragePassRush').mockImplementation(async (id, p) => {
      calls.push(`team:${id}:${p?.side}:${p?.season}`);
      return coverageFixtureFor('dense');
    });
    const player = vi.spyOn(api.nflAnalyticsAPI, 'playerCoveragePassRush').mockImplementation(async (id, p) => {
      calls.push(`player:${id}:${p?.season}`);
      return coverageFixtureFor('dense', { kind: 'qb' });
    });
    const base = { defenseId: '12', offenseId: '3', qbId: '77', season: 'total' as const };

    const a = renderHook(() => useMatchupCoverage({ ...base, by: 'team' }), { wrapper });
    await waitFor(() => expect(a.result.current.offense.resp).toBeDefined());
    expect(calls.sort()).toEqual(['team:12:defense:total', 'team:3:offense:total']);
    expect(player).not.toHaveBeenCalled();
    cleanup();

    calls.length = 0;
    const b = renderHook(() => useMatchupCoverage({ ...base, by: 'qb' }), { wrapper });
    await waitFor(() => expect(b.result.current.offense.resp).toBeDefined());
    expect(calls.sort()).toEqual(['player:77:total', 'team:12:defense:total']);
    expect(b.result.current.offense.isPlaceholderData).toBe(false);
    expect(typeof b.result.current.defense.refetch).toBe('function');
    team.mockRestore();
    player.mockRestore();
  });
});
