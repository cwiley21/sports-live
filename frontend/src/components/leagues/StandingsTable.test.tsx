import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StandingsTable } from './StandingsTable';
import type { StandingsTeam } from '../../api/standings';

const team = (over: Partial<StandingsTeam> = {}): StandingsTeam => ({
  team_id: '1',
  abbreviation: 'AAA',
  name: 'Alpha',
  short_name: 'Alpha',
  logo: null,
  seed: 1,
  wins: 10,
  losses: 2,
  ties: 0,
  win_pct: 0.833,
  games_behind: 0,
  home: null,
  away: null,
  diff: 50,
  streak: 'W3',
  last_ten: null,
  clincher: 'x',
  zone: null,
  ...over,
});

const SEED = 'Seed unavailable: tiebreakers not applied';
const CLINCH = 'Clinch status unavailable from database standings';

function renderTable(props: { dbSource?: boolean; showSeed?: boolean }) {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
    <MemoryRouter>
      <StandingsTable
        sport="nfl"
        caption="cap"
        teams={[team()]}
        hasLastTen={false}
        showSeed={props.showSeed ?? true}
        dbSource={props.dbSource}
      />
    </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('StandingsTable', () => {
  it('renders unavailable seed and clinch cells for DB data', () => {
    renderTable({ dbSource: true });
    const seed = screen.getByLabelText(SEED);
    expect(seed.textContent).toBe('—');
    expect(seed.getAttribute('title')).toBe(SEED);
    const clinch = screen.getByLabelText(CLINCH);
    expect(clinch.textContent).toBe('—');
    expect(clinch.getAttribute('title')).toBe(CLINCH);
    expect(clinch.className).toContain('lg-mark--muted');
  });

  it('is unchanged for ESPN data', () => {
    renderTable({});
    expect(screen.queryByLabelText(SEED)).toBeNull();
    expect(screen.queryByLabelText(CLINCH)).toBeNull();
    expect(screen.getByText('Clinched playoff spot')).toBeTruthy();
    expect(screen.getAllByText('1').length).toBeGreaterThan(0);
  });

  it('omits the seed cell when showSeed is false even for DB data', () => {
    renderTable({ dbSource: true, showSeed: false });
    expect(screen.queryByLabelText(SEED)).toBeNull();
    expect(screen.getByLabelText(CLINCH)).toBeTruthy();
  });
});
