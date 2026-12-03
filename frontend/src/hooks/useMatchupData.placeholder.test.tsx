import type { ReactNode } from 'react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderHook, waitFor, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as fx from '../dev-fixtures/passRushFixtures';
import type { PassRushResponse } from '../api/nflAnalytics';

const teamPassRush = vi.hoisted(() => vi.fn());
const teamCoveragePassRush = vi.hoisted(() => vi.fn());
vi.mock('../api/nflAnalytics', () => ({
  nflAnalyticsAPI: {
    teamPassRush,
    playerPassRush: vi.fn(),
    teamCoveragePassRush,
    playerCoveragePassRush: vi.fn(),
  },
}));

import { useMatchupData } from './useMatchupData';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('useMatchupData placeholder flag (CR-01)', () => {
  it('flags the previous team response as placeholder until the new team resolves', async () => {
    let release: (r: PassRushResponse) => void = () => {};
    teamPassRush.mockImplementation((id: string) =>
      id === '3' ? Promise.resolve(fx.fixtureReady) : new Promise((res) => (release = res)),
    );
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
    );
    const base = { offenseId: null, qbId: null, by: 'team' as const, season: null };
    const { result, rerender } = renderHook(({ id }) => useMatchupData({ ...base, defenseId: id }), {
      wrapper,
      initialProps: { id: '3' },
    });
    await waitFor(() => expect(result.current.defense.resp).toBeDefined());
    expect(result.current.defense.isPlaceholderData).toBe(false);
    rerender({ id: '12' });
    await waitFor(() => expect(teamPassRush).toHaveBeenCalledWith('12', expect.anything()));
    expect(result.current.defense.resp).toBe(fx.fixtureReady);
    expect(result.current.defense.isPlaceholderData).toBe(true);
    release(fx.fixtureDense);
    await waitFor(() => expect(result.current.defense.isPlaceholderData).toBe(false));
    expect(result.current.defense.resp).toBe(fx.fixtureDense);
  });
});

describe('useMatchupCoverage placeholder flag', () => {
  it('flags the previous defense coverage response as placeholder until the new team resolves', async () => {
    const { coverageFixtureFor } = await import('../dev-fixtures/coverageFixtures');
    const { useMatchupCoverage } = await import('./useMatchupData');
    const first = coverageFixtureFor('dense');
    let release: (r: typeof first) => void = () => {};
    teamCoveragePassRush.mockImplementation((id: string) =>
      id === '3' ? Promise.resolve(first) : new Promise((res) => (release = res)),
    );
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
    );
    const base = { offenseId: null, qbId: null, by: 'team' as const, season: null };
    const { result, rerender } = renderHook(({ id }) => useMatchupCoverage({ ...base, defenseId: id }), {
      wrapper,
      initialProps: { id: '3' },
    });
    await waitFor(() => expect(result.current.defense.resp).toBeDefined());
    expect(result.current.defense.isPlaceholderData).toBe(false);
    rerender({ id: '12' });
    await waitFor(() => expect(teamCoveragePassRush).toHaveBeenCalledWith('12', expect.anything()));
    expect(result.current.defense.isPlaceholderData).toBe(true);
    release(coverageFixtureFor('sparse'));
    await waitFor(() => expect(result.current.defense.isPlaceholderData).toBe(false));
  });
});
