import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('./client', () => ({ api: { get: vi.fn() } }));

import { api } from './client';
import { nflAnalyticsAPI } from './nflAnalytics';

const get = vi.mocked(api.get);

describe('coverage pass-rush client', () => {
  beforeEach(() => {
    get.mockReset();
    get.mockResolvedValue({ data: { ok: true } } as never);
  });

  it('team request carries season and side, no scope', async () => {
    await nflAnalyticsAPI.teamCoveragePassRush('12', { season: 2024, side: 'offense' });
    expect(get).toHaveBeenCalledWith('/analytics/nfl/teams/12/coverage-pass-rush', {
      params: { season: 2024, side: 'offense' },
    });
  });

  it('total maps to scope=total with no season', async () => {
    await nflAnalyticsAPI.teamCoveragePassRush('12', { season: 'total' });
    const params = (get.mock.calls[0][1] as { params: Record<string, unknown> }).params;
    expect(params.scope).toBe('total');
    expect('season' in params).toBe(false);
  });

  it('player request omits side and encodes the id', async () => {
    await nflAnalyticsAPI.playerCoveragePassRush('a/b', { season: 2023, side: 'offense' });
    expect(get.mock.calls[0][0]).toBe('/analytics/nfl/players/a%2Fb/coverage-pass-rush');
    const params = (get.mock.calls[0][1] as { params: Record<string, unknown> }).params;
    expect('side' in params).toBe(false);
    expect(params.season).toBe(2023);
  });
});
