import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { throwZoneFixtureFor, runGapFixtureFor } from '../../../dev-fixtures/fieldViewFixtures';

const zHook = vi.fn();
const gHook = vi.fn();
vi.mock('../../../hooks/useNflSpatial', () => ({
  useTeamThrowZones: (...a: unknown[]) => zHook(...a),
  useTeamRunGaps: (...a: unknown[]) => gHook(...a),
}));

import { FieldViewTeamSection } from './FieldViewTeamSection';

const ok = (data: unknown, extra = {}) => ({ data, isError: false, isPending: false, refetch: vi.fn(), ...extra });

beforeEach(() => {
  zHook.mockReset();
  gHook.mockReset();
  zHook.mockReturnValue(ok(throwZoneFixtureFor('dense')));
  gHook.mockReturnValue(ok(runGapFixtureFor('dense')));
});
afterEach(cleanup);

const section = (over: Partial<Parameters<typeof FieldViewTeamSection>[0]> = {}) => (
  <FieldViewTeamSection
    teamId="12"
    teamAbbr="KC"
    side="offense"
    onSide={() => {}}
    zonesSeason={null}
    onZonesSeason={() => {}}
    gapsSeason={null}
    onGapsSeason={() => {}}
    {...over}
  />
);

describe('FieldViewTeamSection', () => {
  it('renders both blocks and calls the hooks with team and side', () => {
    const { rerender } = render(section());
    expect(screen.getByRole('heading', { name: 'Throw zones' })).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'Run gaps' })).toBeTruthy();
    expect(zHook).toHaveBeenCalledWith('12', { season: null, side: 'offense' });
    expect(gHook).toHaveBeenCalledWith('12', { season: null, side: 'offense' });
    rerender(section({ side: 'defense' }));
    expect(zHook).toHaveBeenLastCalledWith('12', { season: null, side: 'defense' });
    expect(gHook).toHaveBeenLastCalledWith('12', { season: null, side: 'defense' });
  });

  it('side toggle reads Offense / Defense and reports both', () => {
    const onSide = vi.fn();
    const { container } = render(section({ onSide }));
    fireEvent.click(screen.getByRole('button', { name: 'Defense' }));
    expect(onSide).toHaveBeenCalledWith('defense');
    fireEvent.click(screen.getByRole('button', { name: 'Offense' }));
    expect(onSide).toHaveBeenCalledWith('offense');
    expect(container.textContent).not.toContain(['Offense', 'faced'].join(' '));
  });

  it('season options come from the payload; choosing one reports once', () => {
    const onZonesSeason = vi.fn();
    const onGapsSeason = vi.fn();
    render(section({ onZonesSeason, onGapsSeason }));
    const zsel = document.getElementById('ax-fv-zsn-12') as HTMLSelectElement;
    expect(Array.from(zsel.options).map((o) => o.value).sort()).toEqual(['2021', '2022', '2023', '2024', '2025']);
    expect(zsel.value).toBe('2025');
    fireEvent.change(zsel, { target: { value: '2023' } });
    expect(onZonesSeason).toHaveBeenCalledTimes(1);
    expect(onZonesSeason).toHaveBeenCalledWith(2023);
    const gsel = document.getElementById('ax-fv-gsn-12') as HTMLSelectElement;
    fireEvent.change(gsel, { target: { value: '2022' } });
    expect(onGapsSeason).toHaveBeenCalledTimes(1);
    expect(onGapsSeason).toHaveBeenCalledWith(2022);
  });

  it('shows the season-in-progress note only for a partial season', () => {
    const partial = { ...throwZoneFixtureFor('dense'), season_in_progress: true, season_games_scored: 168 };
    zHook.mockReturnValue(ok(partial));
    const { container, rerender } = render(section());
    expect(container.textContent).toContain('Season in progress: 168 games');
    zHook.mockReturnValue(ok(throwZoneFixtureFor('dense')));
    rerender(section());
    expect(container.textContent).not.toContain('Season in progress');
  });

  it('never renders placeholder data; shows the loading skeleton', () => {
    zHook.mockReturnValue(ok(throwZoneFixtureFor('dense'), { isPlaceholderData: true }));
    gHook.mockReturnValue(ok(runGapFixtureFor('dense'), { isPlaceholderData: true }));
    render(section());
    expect(screen.getByText('Loading throw zones')).toBeTruthy();
    expect(screen.getByText('Loading run gaps')).toBeTruthy();
    expect(document.querySelector('svg')).toBeNull();
  });

  it('a throw-zone error shows its own retry while run gaps still render', () => {
    const refetch = vi.fn();
    zHook.mockReturnValue({ data: undefined, isError: true, isPending: false, refetch });
    render(section());
    expect(screen.getByText("Throw zones didn't load.")).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Retry throw zones' }));
    expect(refetch).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('heading', { name: 'Run gaps' })).toBeTruthy();
  });
});
