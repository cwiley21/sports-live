import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { throwZoneFixtureFor, runGapFixtureFor } from '../dev-fixtures/fieldViewFixtures';

const zHook = vi.fn();
const gHook = vi.fn();
const rHook = vi.fn();
vi.mock('../hooks/useNflSpatial', () => ({
  usePlayerThrowZones: (...a: unknown[]) => zHook(...a),
  usePlayerRunGaps: (...a: unknown[]) => gHook(...a),
  usePlayerRoutes: (...a: unknown[]) => rHook(...a),
}));

const profileRef: { current: unknown } = { current: null };
vi.mock('../hooks/usePlayerQueries', () => ({
  usePlayerProfile: () => ({ data: profileRef.current, isLoading: false, error: null }),
  usePlayerOverview: () => ({ data: undefined, isLoading: true, isError: false }),
}));

const advRef: { current: { data?: unknown; isLoading?: boolean; isError?: boolean } } = { current: {} };
vi.mock('../hooks/useNflAnalytics', () => ({
  usePlayerAdvanced: () => ({ data: undefined, isLoading: false, isError: false, isFetching: false, refetch: vi.fn(), ...advRef.current }),
  usePins: () => ({ data: undefined }),
  useSetPins: () => ({ mutate: vi.fn(), isError: false }),
  PIN_ERROR_MESSAGE: 'pin error',
}));

const nbaCalls = vi.fn();
vi.mock('../hooks/useNbaAnalytics', () => ({
  useNbaPlayerAdvanced: (...a: unknown[]) => {
    nbaCalls(...a);
    return { data: undefined, isLoading: false, isError: false, isFetching: false, refetch: vi.fn() };
  },
}));

vi.mock('../components/nba/NbaAdvancedTab', () => ({ NbaAdvancedTab: () => <div>nba advanced</div> }));
vi.mock('../components/player/OverviewTab', () => ({
  OverviewSkeleton: () => <div />,
  OverviewTab: () => <div>overview tab</div>,
}));
vi.mock('../components/player/PlayerHeader', () => ({ PlayerHeader: () => <div /> }));

import { PlayerPage } from './PlayerPage';

const ok = (data: unknown, extra = {}) => ({
  data,
  isError: false,
  isPending: false,
  isPlaceholderData: false,
  refetch: vi.fn(),
  ...extra,
});
const none = () => ok(undefined, { isPending: true });

const profile = (pos: string, sport = 'nfl') => ({
  espn_id: '99',
  sport,
  name: 'Ace Player',
  position_abbr: pos,
  headshot_url: null,
  seasons_available: [],
});

const usable = (over = {}) => ({
  has_usable_group: true,
  groups: [],
  tile_keys: [],
  pinned_keys: [],
  windows: [],
  seasons: [2025],
  season: 2025,
  window: 'season',
  takeaways: {},
  attribution: { ngs: false },
  player: { position: 'QB' },
  form: null,
  season_only_note: false,
  ...over,
});

const page = (sport: 'nfl' | 'nba' = 'nfl', url = '/?tab=advanced') =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <PlayerPage sport={sport} espnId="99" />
    </MemoryRouter>,
  );

const unavailableZones = () => ok({ ...throwZoneFixtureFor('empty'), available: false, cells: [] });

beforeEach(() => {
  zHook.mockReset().mockReturnValue(none());
  gHook.mockReset().mockReturnValue(none());
  rHook.mockReset().mockReturnValue(none());
  nbaCalls.mockReset();
  advRef.current = {};
  profileRef.current = profile('QB');
});
afterEach(cleanup);

const hasAdvancedTab = () => screen.queryByRole('tab', { name: 'Advanced' }) != null;

describe('PlayerPage field view gate', () => {
  it('NFL RB without usable stats but with run-gap data shows the tab and Field view', () => {
    profileRef.current = profile('RB');
    advRef.current = { data: usable({ has_usable_group: false }) };
    gHook.mockReturnValue(ok(runGapFixtureFor('dense')));
    page();
    expect(hasAdvancedTab()).toBe(true);
    expect(screen.getByRole('heading', { name: 'Field view' })).toBeTruthy();
  });

  it('NFL QB with usable stats and no field data keeps the tab, no Field view', () => {
    advRef.current = { data: usable() };
    zHook.mockReturnValue(unavailableZones());
    page();
    expect(hasAdvancedTab()).toBe(true);
    expect(screen.queryByRole('heading', { name: 'Field view' })).toBeNull();
  });

  it('NFL player with neither has no tab and falls back to overview', () => {
    advRef.current = { data: usable({ has_usable_group: false }) };
    zHook.mockReturnValue(unavailableZones());
    page();
    expect(hasAdvancedTab()).toBe(false);
    expect(screen.getByText('overview tab')).toBeTruthy();
  });

  it('NBA path issues no field view queries and ignores field data', () => {
    profileRef.current = profile('PG', 'nba');
    zHook.mockReturnValue(ok(throwZoneFixtureFor('dense')));
    page('nba');
    for (const h of [zHook, gHook, rHook]) expect(h.mock.calls.every((c) => c[0] === undefined)).toBe(true);
    expect(hasAdvancedTab()).toBe(false);
  });

  it('Field view renders while the advanced metrics are loading, errored or empty', () => {
    profileRef.current = profile('RB');
    gHook.mockReturnValue(ok(runGapFixtureFor('dense')));
    for (const adv of [{ isLoading: true }, { isError: true }, { data: usable({ has_usable_group: false }) }]) {
      advRef.current = adv;
      const { unmount } = page();
      expect(hasAdvancedTab()).toBe(true);
      expect(screen.getByRole('heading', { name: 'Field view' })).toBeTruthy();
      unmount();
    }
  });
});
