import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';

vi.mock('../api/nflAnalytics', () => ({
  nflAnalyticsAPI: { teamPassRush: vi.fn(), playerPassRush: vi.fn() },
}));

import { nflAnalyticsAPI } from '../api/nflAnalytics';
import { useTeamPassRush, usePlayerPassRush } from './useNflSpatial';

const team = vi.mocked(nflAnalyticsAPI.teamPassRush);
const player = vi.mocked(nflAnalyticsAPI.playerPassRush);

function setup() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  );
  return { qc, wrapper };
}

describe('useNflSpatial', () => {
  beforeEach(() => {
    team.mockReset();
    player.mockReset();
  });

  it('useTeamPassRush calls the client once and returns data', async () => {
    team.mockResolvedValue({ season: 2025 } as never);
    const { wrapper } = setup();
    const { result } = renderHook(
      () => useTeamPassRush('12', { season: 2025, side: 'defense' }),
      { wrapper },
    );
    await waitFor(() => expect(result.current.data).toEqual({ season: 2025 }));
    expect(team).toHaveBeenCalledTimes(1);
    expect(team).toHaveBeenCalledWith('12', { season: 2025, side: 'defense' });
  });

  it('does not call the API without an id', () => {
    const { wrapper } = setup();
    renderHook(() => useTeamPassRush(undefined), { wrapper });
    renderHook(() => usePlayerPassRush(undefined), { wrapper });
    expect(team).not.toHaveBeenCalled();
    expect(player).not.toHaveBeenCalled();
  });

  it('uses separate cache entries per side under the nfl-analytics root', async () => {
    team.mockResolvedValue({ season: 2025 } as never);
    const { qc, wrapper } = setup();
    const a = renderHook(() => useTeamPassRush('12', { side: 'defense' }), { wrapper });
    const b = renderHook(() => useTeamPassRush('12', { side: 'offense' }), { wrapper });
    await waitFor(() => expect(a.result.current.data).toBeDefined());
    await waitFor(() => expect(b.result.current.data).toBeDefined());
    expect(team).toHaveBeenCalledTimes(2);
    const keys = qc.getQueryCache().getAll().map((q) => q.queryKey);
    expect(keys).toHaveLength(2);
    keys.forEach((k) => expect(k[0]).toBe('nfl-analytics'));
    expect(JSON.stringify(keys[0])).not.toEqual(JSON.stringify(keys[1]));
  });

  it('sets isError and does not retry on rejection', async () => {
    player.mockRejectedValue(new Error('boom'));
    const { wrapper } = setup();
    const { result } = renderHook(() => usePlayerPassRush('99', { season: 2025 }), { wrapper });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(player).toHaveBeenCalledTimes(1);
  });
});
