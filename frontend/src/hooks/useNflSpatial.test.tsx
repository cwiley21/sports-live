import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';

vi.mock('../api/nflAnalytics', () => ({
  nflAnalyticsAPI: {
    teamPassRush: vi.fn(),
    teamCoveragePassRush: vi.fn(),
    playerCoveragePassRush: vi.fn(),
    playerPassRush: vi.fn(),
    throwZonesTeam: vi.fn(),
    throwZonesPlayer: vi.fn(),
    runGapsTeam: vi.fn(),
    runGapsPlayer: vi.fn(),
    routesPlayer: vi.fn(),
    gameDrives: vi.fn(),
  },
}));

import { nflAnalyticsAPI } from '../api/nflAnalytics';
import {
  useTeamPassRush,
  usePlayerPassRush,
  useTeamCoverageRush,
  usePlayerCoverageRush,
  useTeamThrowZones,
  usePlayerThrowZones,
  useTeamRunGaps,
  usePlayerRunGaps,
  usePlayerRoutes,
  useGameDrives,
} from './useNflSpatial';
import { DETAIL_POLL_MS } from './useGamesQuery';

const team = vi.mocked(nflAnalyticsAPI.teamPassRush);
const player = vi.mocked(nflAnalyticsAPI.playerPassRush);
const api = nflAnalyticsAPI as unknown as Record<string, ReturnType<typeof vi.fn>>;
const NEW_METHODS = [
  'throwZonesTeam',
  'throwZonesPlayer',
  'runGapsTeam',
  'runGapsPlayer',
  'routesPlayer',
  'gameDrives',
];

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
    NEW_METHODS.forEach((k) => api[k].mockReset());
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

  describe('field view hooks', () => {
    it('useTeamThrowZones passes params and keys differ by side', async () => {
      api.throwZonesTeam.mockResolvedValue({ season: 2025 });
      const { qc, wrapper } = setup();
      const a = renderHook(() => useTeamThrowZones('12', { season: 2025, side: 'offense' }), { wrapper });
      const b = renderHook(() => useTeamThrowZones('12', { season: 2025, side: 'defense' }), { wrapper });
      await waitFor(() => expect(a.result.current.data).toBeDefined());
      await waitFor(() => expect(b.result.current.data).toBeDefined());
      expect(api.throwZonesTeam).toHaveBeenCalledTimes(2);
      expect(api.throwZonesTeam).toHaveBeenCalledWith('12', { season: 2025, side: 'offense' });
      const keys = qc.getQueryCache().getAll().map((q) => q.queryKey);
      keys.forEach((k) => expect(k[0]).toBe('nfl-analytics'));
      expect(JSON.stringify(keys[0])).not.toEqual(JSON.stringify(keys[1]));
    });

    it('is disabled without an id for every new hook', () => {
      const { wrapper } = setup();
      renderHook(() => useTeamThrowZones(undefined), { wrapper });
      renderHook(() => usePlayerThrowZones(undefined), { wrapper });
      renderHook(() => useTeamRunGaps(undefined), { wrapper });
      renderHook(() => usePlayerRunGaps(undefined), { wrapper });
      renderHook(() => usePlayerRoutes(undefined), { wrapper });
      renderHook(() => useGameDrives(undefined, true), { wrapper });
      NEW_METHODS.forEach((k) => expect(api[k]).not.toHaveBeenCalled());
    });

    it('player hooks send role and season', async () => {
      api.throwZonesPlayer.mockResolvedValue({});
      api.runGapsPlayer.mockResolvedValue({});
      api.routesPlayer.mockResolvedValue({});
      api.runGapsTeam.mockResolvedValue({});
      const { wrapper } = setup();
      renderHook(() => usePlayerThrowZones('9', { season: 2024, role: 'receiver' }), { wrapper });
      renderHook(() => usePlayerThrowZones('9', { season: 2024, role: 'passer' }), { wrapper });
      renderHook(() => usePlayerRunGaps('9', { season: 2024 }), { wrapper });
      renderHook(() => usePlayerRoutes('9', { season: 2024 }), { wrapper });
      renderHook(() => useTeamRunGaps('12', { season: 2024, side: 'defense' }), { wrapper });
      await waitFor(() => expect(api.routesPlayer).toHaveBeenCalledWith('9', { season: 2024 }));
      await waitFor(() => expect(api.runGapsTeam).toHaveBeenCalled());
      expect(api.throwZonesPlayer).toHaveBeenCalledWith('9', { season: 2024, role: 'receiver' });
      expect(api.throwZonesPlayer).toHaveBeenCalledWith('9', { season: 2024, role: 'passer' });
      expect(api.runGapsPlayer).toHaveBeenCalledWith('9', { season: 2024 });
      expect(api.runGapsTeam).toHaveBeenCalledWith('12', { season: 2024, side: 'defense' });
    });

    it('useGameDrives polls at DETAIL_POLL_MS only when live', async () => {
      api.gameDrives.mockResolvedValue({ drives: [] });
      const { qc, wrapper } = setup();
      renderHook(() => useGameDrives('401', true), { wrapper });
      renderHook(() => useGameDrives('402', false), { wrapper });
      await waitFor(() => expect(api.gameDrives).toHaveBeenCalledTimes(2));
      const opt = (id: string) =>
        qc.getQueryCache().find({ queryKey: ['nfl-analytics', 'drives', id] })!.observers[0].options
          .refetchInterval;
      expect(DETAIL_POLL_MS).toBe(15000);
      expect(opt('401')).toBe(15000);
      expect(opt('402')).toBe(false);
    });

    it('useGameDrives refetches once when the game leaves the live state', async () => {
      api.gameDrives.mockResolvedValue({ drives: [] });
      const { wrapper } = setup();
      const { rerender } = renderHook(({ live }) => useGameDrives('403', live), {
        wrapper,
        initialProps: { live: true },
      });
      await waitFor(() => expect(api.gameDrives).toHaveBeenCalledTimes(1));
      rerender({ live: false });
      await waitFor(() => expect(api.gameDrives).toHaveBeenCalledTimes(2));
    });

    it('sets isError and calls the API once on rejection', async () => {
      api.gameDrives.mockRejectedValue(new Error('boom'));
      const { wrapper } = setup();
      const { result } = renderHook(() => useGameDrives('500', false), { wrapper });
      await waitFor(() => expect(result.current.isError).toBe(true));
      expect(api.gameDrives).toHaveBeenCalledTimes(1);
    });
  });

  describe('coverage hooks', () => {
    it('keys start with the coverage root, differ by scope, disabled without id', async () => {
      api.teamCoveragePassRush.mockReset();
      api.playerCoveragePassRush.mockReset();
      api.teamCoveragePassRush.mockResolvedValue({ season: 2025 });
      const { qc, wrapper } = setup();
      const a = renderHook(() => useTeamCoverageRush('12', { season: 2024 }), { wrapper });
      const b = renderHook(() => useTeamCoverageRush('12', { season: 'total' }), { wrapper });
      await waitFor(() => expect(a.result.current.data).toBeDefined());
      await waitFor(() => expect(b.result.current.data).toBeDefined());
      const keys = qc.getQueryCache().getAll().map((q) => q.queryKey);
      expect(keys).toHaveLength(2);
      keys.forEach((k) => {
        expect(k[0]).toBe('nfl-analytics');
        expect(k[1]).toBe('coverage-pass-rush');
      });
      expect(JSON.stringify(keys[0])).not.toEqual(JSON.stringify(keys[1]));
      renderHook(() => useTeamCoverageRush(undefined), { wrapper });
      renderHook(() => usePlayerCoverageRush(undefined), { wrapper });
      expect(api.teamCoveragePassRush).toHaveBeenCalledTimes(2);
      expect(api.playerCoveragePassRush).not.toHaveBeenCalled();
    });
  });
});
