import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import {
  MATCHUP_KEYS,
  buildMatchupSearch,
  parseMatchupParams,
  sameParams,
} from './matchupParams';
import { AnalyticsPage, parseSection } from '../../../pages/AnalyticsPage';

vi.mock('./MatchupView', () => ({ MatchupView: () => <div>matchup-view</div> }));
vi.mock('../league/NflLeagueView', () => ({ NflLeagueView: () => <div>league-view</div> }));
vi.mock('../league/NbaLeagueView', () => ({ NbaLeagueView: () => <div>nba-league-view</div> }));
vi.mock('../public/NflPublicView', () => ({ NflPublicView: () => <div>slate-view</div> }));
vi.mock('../public/NbaPublicView', () => ({ NbaPublicView: () => <div>nba-view</div> }));
vi.mock('../../lab/LabTab', () => ({ LabTab: () => <div>lab</div> }));

afterEach(cleanup);
const P = (s: string) => new URLSearchParams(s);

describe('parseMatchupParams', () => {
  it('reads valid values and nulls invalid ones', () => {
    expect(parseMatchupParams(P('defense=12&offense=3&qb=3139477&by=qb&mseason=2024'))).toEqual({
      defense: '12',
      offense: '3',
      qb: '3139477',
      by: 'qb',
      mseason: 2024,
      mcov: 'all',
      mcsn: null,
    });
    const bad = parseMatchupParams(P('defense=abc&offense=1234567&qb=../x&by=zzz&mseason=2015'));
    expect(bad).toEqual({ defense: null, offense: null, qb: null, by: 'team', mseason: null, mcov: 'all', mcsn: null });
    expect(parseMatchupParams(P('mseason=21000')).mseason).toBeNull();
    expect(parseMatchupParams(P('')).by).toBe('team');
  });
});

describe('buildMatchupSearch', () => {
  it('keeps section, preserves unrelated keys, drops nulls, enforces exclusivity', () => {
    const cur = P('section=matchup&sport=nfl&defense=12&offense=3');
    const next = buildMatchupSearch({ defense: null, mseason: '2024' }, cur);
    expect(next.section).toBe('matchup');
    expect(next.sport).toBe('nfl');
    expect(next.defense).toBeUndefined();
    expect(next.mseason).toBe('2024');
    const team = buildMatchupSearch({ by: 'team' }, P('section=matchup&qb=5&by=qb'));
    expect(team.qb).toBeUndefined();
    expect(team.by).toBeUndefined();
    const qb = buildMatchupSearch({ by: 'qb', qb: '5' }, P('section=matchup&offense=3'));
    expect(qb.offense).toBeUndefined();
    expect(qb.by).toBe('qb');
    expect(qb.qb).toBe('5');
  });

  it('is order-insensitive against params holding the same values', () => {
    const params = P('offense=3&section=matchup&defense=12');
    const next = buildMatchupSearch({ defense: '12', offense: '3' }, params);
    expect(sameParams(next, params)).toBe(true);
    expect(MATCHUP_KEYS).toContain('mseason');
  });
});

describe('mcov and mcsn', () => {
  it('are matchup keys and parse by allow-list', () => {
    expect(MATCHUP_KEYS).toContain('mcov');
    expect(MATCHUP_KEYS).toContain('mcsn');
    expect(parseMatchupParams(P('mcov=cover-1&mcsn=total'))).toMatchObject({ mcov: 'cover-1', mcsn: 'total' });
    expect(parseMatchupParams(P('mcov=other&mcsn=2024'))).toMatchObject({ mcov: 'other', mcsn: 2024 });
    expect(parseMatchupParams(P('mcov=top2')).mcov).toBe('top2');
  });

  it('invalid values fall back to the defaults and are never echoed', () => {
    const bad = parseMatchupParams(P('mcov=../x&mcsn=20245'));
    expect(bad.mcov).toBe('all');
    expect(bad.mcsn).toBeNull();
    expect(parseMatchupParams(P('mcov=ALL')).mcov).toBe('all');
    expect(parseMatchupParams(P('mcov=aaaaaaaaaaaaaaaaaaaaaaaa')).mcov).toBe('all');
    expect(parseMatchupParams(P('mcsn=2015')).mcsn).toBeNull();
  });

  it('buildMatchupSearch sets and clears mcov, keeps section and the rest', () => {
    const cur = P('section=matchup&defense=12&offense=3');
    const set = buildMatchupSearch({ mcov: 'cover-1' }, cur);
    expect(set).toMatchObject({ section: 'matchup', defense: '12', offense: '3', mcov: 'cover-1' });
    const cleared = buildMatchupSearch({ mcov: null }, P('section=matchup&defense=12&mcov=cover-1'));
    expect(cleared.mcov).toBeUndefined();
    expect(cleared.defense).toBe('12');
    const same = P('section=matchup&defense=12&mcov=cover-1');
    expect(sameParams(buildMatchupSearch({ mcov: 'cover-1' }, same), same)).toBe(true);
  });
});

describe('parseSection', () => {
  it('whitelists matchup for NFL only', () => {
    expect(parseSection('nfl', P('section=matchup'))).toBe('matchup');
    expect(parseSection('nfl', P(''))).toBe('slate');
    expect(parseSection('nfl', P('section=league'))).toBe('league');
    expect(parseSection('nba', P('section=matchup'))).toBe('league');
  });
});

function Where() {
  const loc = useLocation();
  return <output data-testid="loc">{loc.search}</output>;
}

describe('changeSection', () => {
  it('drops the matchup keys when leaving the Matchups tab', () => {
    const search = '?section=matchup&defense=12&offense=3&qb=4&by=qb&mseason=2024';
    for (const [label, expected] of [
      ['League', 'league-view'],
      ['Model slate', 'slate-view'],
    ] as const) {
      cleanup();
      render(
        <MemoryRouter initialEntries={[`/analytics${search}`]}>
          <AnalyticsPage />
          <Where />
        </MemoryRouter>,
      );
      expect(screen.getByText('matchup-view')).toBeTruthy();
      fireEvent.click(screen.getByRole('tab', { name: label }));
      expect(screen.getByText(expected)).toBeTruthy();
      const loc = screen.getByTestId('loc').textContent ?? '';
      for (const k of MATCHUP_KEYS) expect(loc).not.toContain(`${k}=`);
    }
    cleanup();
    render(
      <MemoryRouter initialEntries={['/analytics']}>
        <AnalyticsPage />
      </MemoryRouter>,
    );
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['League', 'Model slate', 'Matchups', 'Model Lab']);
  });
});
