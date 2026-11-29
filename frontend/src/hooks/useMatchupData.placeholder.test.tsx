import type { ReactNode } from 'react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderHook, waitFor, cleanup } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import * as fx from '../dev-fixtures/passRushFixtures';
import type { PassRushResponse } from '../api/nflAnalytics';

const teamPassRush = vi.hoisted(() => vi.fn());
vi.mock('../api/nflAnalytics', () => ({
  nflAnalyticsAPI: { teamPassRush, playerPassRush: vi.fn() },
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
