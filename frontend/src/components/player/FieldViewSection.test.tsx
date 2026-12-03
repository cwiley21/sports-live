import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, renderHook } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import type { ReactNode } from 'react';
import { throwZoneFixtureFor, runGapFixtureFor, routeFixtureFor } from '../../dev-fixtures/fieldViewFixtures';

const zHook = vi.fn();
const gHook = vi.fn();
const rHook = vi.fn();
vi.mock('../../hooks/useNflSpatial', () => ({
  usePlayerThrowZones: (...a: unknown[]) => zHook(...a),
  usePlayerRunGaps: (...a: unknown[]) => gHook(...a),
  usePlayerRoutes: (...a: unknown[]) => rHook(...a),
}));

import { FieldViewSection, useFieldViewAvailable } from './FieldViewSection';

const ok = (data: unknown, extra = {}) => ({
  data,
  isError: false,
  isPending: false,
  isPlaceholderData: false,
  refetch: vi.fn(),
  ...extra,
});

function Loc() {
  const l = useLocation();
  return <span data-testid="loc">{l.search}</span>;
}

const wrap =
  (initial = '/') =>
  ({ children }: { children: ReactNode }) => (
    <MemoryRouter initialEntries={[initial]}>
      {children}
      <Loc />
    </MemoryRouter>
  );

const section = (pos: string | null, initial = '/') =>
  render(<FieldViewSection espnId="99" positionAbbr={pos} subjectName="Ace" />, { wrapper: wrap(initial) });

const idsOf = (m: ReturnType<typeof vi.fn>) => m.mock.calls.map((c) => c[0]);

beforeEach(() => {
  zHook.mockReset().mockReturnValue(ok(throwZoneFixtureFor('dense')));
  gHook.mockReset().mockReturnValue(ok(runGapFixtureFor('dense')));
  rHook.mockReset().mockReturnValue(ok(routeFixtureFor('dense')));
});
afterEach(cleanup);

describe('FieldViewSection', () => {
  it('QB: passer zones only, no route or gap request', () => {
    section('QB');
    expect(screen.getByRole('heading', { name: 'Field view' })).toBeTruthy();
    expect(screen.getAllByRole('heading', { name: 'Throw zones' }).length).toBeGreaterThan(0);
    expect(zHook).toHaveBeenCalledWith('99', { season: null, role: 'passer' });
    expect(idsOf(gHook).every((i) => i === undefined)).toBe(true);
    expect(idsOf(rHook).every((i) => i === undefined)).toBe(true);
    expect(screen.queryByRole('heading', { name: 'Run gaps' })).toBeNull();
  });

  it('WR and TE: receiver zones plus route tree', () => {
    for (const pos of ['WR', 'TE']) {
      zHook.mockClear();
      rHook.mockClear();
      const { unmount } = section(pos);
      expect(zHook).toHaveBeenCalledWith('99', { season: null, role: 'receiver' });
      expect(rHook).toHaveBeenCalledWith('99', { season: null });
      expect(screen.getByRole('heading', { name: /Routes/ })).toBeTruthy();
      unmount();
    }
  });

  it('RB and FB: run gaps; K: nothing and no request', () => {
    for (const pos of ['RB', 'FB']) {
      const { unmount } = section(pos);
      expect(screen.getAllByRole('heading', { name: 'Run gaps' }).length).toBeGreaterThan(0);
      expect(gHook).toHaveBeenCalledWith('99', { season: null });
      unmount();
    }
    zHook.mockClear();
    gHook.mockClear();
    rHook.mockClear();
    const { container } = section('K');
    expect(container.querySelector('section')).toBeNull();
    for (const h of [zHook, gHook, rHook]) expect(idsOf(h).every((i) => i === undefined)).toBe(true);
  });

  it('routes fall back to the last completed season and label it', () => {
    const unavailable = {
      ...routeFixtureFor('dense'),
      available: false,
      season: 2026,
      last_completed_season: 2025,
      routes: [],
      total: null,
    };
    rHook.mockImplementation((_id: string | undefined, p: { season: number | null }) =>
      p.season === 2025 ? ok(routeFixtureFor('dense')) : ok(unavailable),
    );
    section('WR');
    expect(rHook).toHaveBeenCalledWith('99', { season: 2025 });
    expect(screen.getByText('Last completed season (2025)')).toBeTruthy();
  });

  it('shows the no-routes message when the fallback season is also unavailable', () => {
    const unavailable = {
      ...routeFixtureFor('dense'),
      available: false,
      season: 2026,
      last_completed_season: 2025,
      routes: [],
      total: null,
    };
    rHook.mockImplementation((_id: string | undefined, p: { season: number | null }) =>
      ok(p.season === 2025 ? { ...unavailable, season: 2025 } : unavailable),
    );
    section('WR');
    expect(screen.getByText('Ace has no routes charted for 2025.')).toBeTruthy();
  });

  it('season picker writes zsn (zones) and gsn (gaps)', () => {
    const { unmount } = section('QB');
    const zsel = document.getElementById('ax-fv-zsn-99') as HTMLSelectElement;
    expect(zsel.value).toBe('2025');
    fireEvent.change(zsel, { target: { value: '2023' } });
    expect(screen.getByTestId('loc').textContent).toBe('?zsn=2023');
    unmount();
    section('RB');
    const gsel = document.getElementById('ax-fv-gsn-99') as HTMLSelectElement;
    fireEvent.change(gsel, { target: { value: '2022' } });
    expect(screen.getByTestId('loc').textContent).toBe('?gsn=2022');
  });

  it('URL season is passed to the query and shown', () => {
    section('QB', '/?zsn=2023');
    expect(zHook).toHaveBeenCalledWith('99', { season: 2023, role: 'passer' });
    expect((document.getElementById('ax-fv-zsn-99') as HTMLSelectElement).value).toBe('2023');
  });

  it('partial season shows the in-progress note', () => {
    zHook.mockReturnValue(ok({ ...throwZoneFixtureFor('dense'), season_in_progress: true, season_games_scored: 168 }));
    const { container } = section('QB');
    expect(container.textContent).toContain('Season in progress: 168 games');
  });

  it('section uses xl spacing and each block handles its own error with retry', () => {
    const refetch = vi.fn();
    zHook.mockReturnValue(ok(undefined, { isError: true, refetch }));
    const { container } = section('WR');
    expect(container.querySelector('section.ax-pr')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Retry throw zones' }));
    expect(refetch).toHaveBeenCalled();
    expect(screen.getByRole('heading', { name: /Routes/ })).toBeTruthy();
  });
});

describe('useFieldViewAvailable', () => {
  const run = (pos: string | null) =>
    renderHook(() => useFieldViewAvailable('99', pos), { wrapper: wrap() }).result.current;

  it('true when the role payload is available', () => {
    expect(run('QB')).toBe(true);
    expect(run('RB')).toBe(true);
    expect(run('WR')).toBe(true);
  });

  it('false when the payload is a 200 with available true but zero attempts or carries', () => {
    zHook.mockReturnValue(ok({ ...throwZoneFixtureFor('empty'), available: true }));
    expect(run('QB')).toBe(false);
    const gaps = runGapFixtureFor('dense');
    gHook.mockReturnValue(ok({ ...gaps, available: true, total: { ...gaps.total, carries: 0 } }));
    expect(run('RB')).toBe(false);
  });

  it('false when unavailable, errored or no role, and only role queries run', () => {
    zHook.mockReturnValue(ok({ ...throwZoneFixtureFor('empty'), available: false, cells: [] }));
    expect(run('QB')).toBe(false);
    gHook.mockReturnValue(ok(undefined, { isError: true }));
    expect(run('RB')).toBe(false);
    zHook.mockClear();
    gHook.mockClear();
    rHook.mockClear();
    expect(run('K')).toBe(false);
    for (const h of [zHook, gHook, rHook]) expect(idsOf(h).every((i) => i === undefined)).toBe(true);
    gHook.mockClear();
    rHook.mockClear();
    run('QB');
    expect(idsOf(gHook).every((i) => i === undefined)).toBe(true);
    expect(idsOf(rHook).every((i) => i === undefined)).toBe(true);
  });
});
