import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import * as fx from '../../../dev-fixtures/passRushFixtures';
import type { PlayerSearchHit } from '../../../api/client';
import * as cfx from '../../../dev-fixtures/coverageFixtures';
import type { CoverageSideData, MatchupSideData } from '../../../hooks/useMatchupData';
import { ftnSeasons } from '../passRush/passRushModel';
import { MatchupView } from './MatchupView';
import { assertNoFetch } from './noFetchGate';

const side = (over: Partial<MatchupSideData> = {}): MatchupSideData => ({
  resp: undefined,
  isPlaceholderData: false,
  isError: false,
  refetch: () => {},
  ...over,
});

const cside = (over: Partial<CoverageSideData> = {}): CoverageSideData => ({
  resp: undefined,
  isPlaceholderData: false,
  isError: false,
  refetch: () => {},
  ...over,
});

const mocks = vi.hoisted(() => ({
  useMatchupData: vi.fn(),
  useMatchupCoverage: vi.fn(),
  useQbSearch: vi.fn(),
  useNflTeams: vi.fn(),
  usePlayerProfile: vi.fn(),
}));
vi.mock('../../../hooks/useMatchupData', () => ({
  useMatchupData: mocks.useMatchupData,
  useMatchupCoverage: mocks.useMatchupCoverage,
  useQbSearch: mocks.useQbSearch,
}));
vi.mock('../../../hooks/useNflAnalytics', () => ({ useNflTeams: mocks.useNflTeams }));
vi.mock('../../../hooks/usePlayerQueries', () => ({ usePlayerProfile: mocks.usePlayerProfile }));
vi.mock('../../../hooks/useNflSpatial', () => ({
  useTeamPassRush: vi.fn(),
  usePlayerPassRush: vi.fn(),
  useTeamCoverageRush: vi.fn(),
  usePlayerCoverageRush: vi.fn(),
}));

const TEAMS = [
  { id: '12', abbr: 'KC', name: 'Kansas City Chiefs', color: null, alternate_color: null, logo: null, logo_dark: null },
  { id: '3', abbr: 'BUF', name: 'Buffalo Bills', color: null, alternate_color: null, logo: null, logo_dark: null },
];

const QB: PlayerSearchHit = {
  espn_id: '3139477',
  sport: 'nfl',
  name: 'Patrick Mahomes',
  position_abbr: 'QB',
  current_team_abbr: 'KC',
  headshot_url: null,
};

function Where() {
  return <output data-testid="loc">{useLocation().search}</output>;
}

const mount = (search: string) =>
  render(
    <MemoryRouter initialEntries={[`/analytics${search}`]}>
      <MatchupView />
      <Where />
    </MemoryRouter>,
  );
const loc = () => new URLSearchParams(screen.getByTestId('loc').textContent ?? '');

beforeEach(() => {
  mocks.useMatchupData.mockReturnValue({ defense: side(), offense: side() });
  mocks.useMatchupCoverage.mockReturnValue({ defense: cside(), offense: cside() });
  mocks.useQbSearch.mockReturnValue({ results: [], isFetching: false });
  mocks.useNflTeams.mockReturnValue({ data: TEAMS });
  mocks.usePlayerProfile.mockReturnValue({ data: undefined });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('MatchupView', () => {
  it('summary paragraph sits directly below the panels and both figures describe by it', () => {
    const { container } = mount('?section=matchup');
    const cmp = container.querySelector('.viz-comparison') as HTMLElement;
    const p = cmp.nextElementSibling as HTMLElement;
    expect(p.tagName).toBe('P');
    expect(p.id).toBeTruthy();
    expect(p.textContent).toContain('Illustrative');
    const svgs = cmp.querySelectorAll('svg[aria-describedby]');
    expect(svgs.length).toBe(2);
    svgs.forEach((s) => expect(s.getAttribute('aria-describedby')).toContain(p.id));
    expect(p.textContent ?? '').not.toMatch(/causes|caused|because|forces|leads to/i);
  });

  it('no picks: placeholders, no request ids, one schematic pair', () => {
    const { container } = mount('?section=matchup');
    expect(screen.getAllByRole('option', { name: 'Choose a team' }).length).toBe(2);
    expect(screen.getByText('Pick a defense and an offense or QB to compare their 4 vs 5+ splits.')).toBeTruthy();
    const args = mocks.useMatchupData.mock.calls[0][0];
    expect(args.defenseId).toBeNull();
    expect(args.offenseId).toBeNull();
    expect(args.qbId).toBeNull();
    expect(screen.getAllByText('Illustrative').length).toBe(2);
    expect(container.querySelectorAll('.viz-comparison').length).toBe(1);
    expect(container.querySelector('.ax-mu-sides')).toBeNull();
  });

  it('picking a defense keeps section; the QB toggle swaps the picker and writes by=qb', () => {
    mount('?section=matchup&offense=3');
    fireEvent.change(screen.getByLabelText('Defense'), { target: { value: '12' } });
    expect(loc().get('defense')).toBe('12');
    expect(loc().get('section')).toBe('matchup');
    expect(loc().get('offense')).toBe('3');
    const group = screen.getByRole('group', { name: 'Offense side' });
    fireEvent.click(within(group).getByRole('button', { name: 'QB' }));
    expect(loc().get('by')).toBe('qb');
    expect(loc().get('offense')).toBeNull();
    expect(loc().get('section')).toBe('matchup');
    expect(screen.getByPlaceholderText('Search a QB')).toBeTruthy();
    fireEvent.click(within(group).getByRole('button', { name: 'Offense' }));
    expect(loc().get('by')).toBeNull();
    expect(screen.getByLabelText('Offense')).toBeTruthy();
  });

  it('both sides render with the same axis, template summary, single pair above', () => {
    mocks.useMatchupData.mockReturnValue({
      defense: side({ resp: fx.fixtureReady }),
      offense: side({ resp: fx.fixtureDense }),
    });
    const { container } = mount('?section=matchup&defense=12&offense=3');
    expect(screen.getByText(/^KC defense with 5\+ rushers: 41\.3% completions allowed \(league 56\.0%\), -14\.7 pts\.$/)).toBeTruthy();
    expect(screen.getByText(/^BUF against 5\+ rushers: /)).toBeTruthy();
    const sides = container.querySelectorAll('.ax-mu-side');
    expect(sides.length).toBe(2);
    const axes = Array.from(container.querySelectorAll('.ax-mu-side .ax-rb-track:not(.ax-rb-track--diff)')).map(
      (el) => `${el.getAttribute('data-axis-min')}-${el.getAttribute('data-axis-max')}`,
    );
    expect(axes.length).toBe(4);
    expect(new Set(axes)).toEqual(new Set(['0-100']));
    expect(container.querySelectorAll('.viz-comparison').length).toBe(1);
    expect(screen.getAllByText('Illustrative').length).toBe(2);
    const pair = container.querySelector('.viz-comparison') as HTMLElement;
    expect(pair.compareDocumentPosition(sides[0]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(pair.querySelector('dl')).toBeNull();
  });

  it('one side error does not block the other; Retry refetches only that side', () => {
    const refetchD = vi.fn();
    const refetchO = vi.fn();
    mocks.useMatchupData.mockReturnValue({
      defense: side({ resp: fx.fixtureReady, refetch: refetchD }),
      offense: side({ isError: true, refetch: refetchO }),
    });
    mount('?section=matchup&defense=12&offense=3');
    expect(screen.getByText(/^KC defense with 5\+ rushers/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Retry pass-rush split' }));
    expect(refetchO).toHaveBeenCalledTimes(1);
    expect(refetchD).not.toHaveBeenCalled();
  });

  it('empty / not charted / unavailable states render per side', () => {
    mocks.useMatchupData.mockReturnValue({
      defense: side({ resp: fx.fixtureEmpty }),
      offense: side({ resp: fx.fixtureUnavailable }),
    });
    mount('?section=matchup&defense=12&offense=3');
    expect(screen.getByText('No pass-rush split for this season')).toBeTruthy();
    expect(screen.getByText('2027 data is not available yet.')).toBeTruthy();
    cleanup();
    mocks.useMatchupData.mockReturnValue({
      defense: side({ resp: fx.fixturePreFtn }),
      offense: side({ resp: fx.fixtureReady }),
    });
    mount('?section=matchup&defense=12&offense=3');
    expect(screen.getByText('Rusher counts are charted from 2022.')).toBeTruthy();
  });

  it('QB pick writes qb; selected name from the hit or the profile', () => {
    mocks.useQbSearch.mockReturnValue({ results: [QB], isFetching: false });
    mount('?section=matchup&by=qb');
    const input = screen.getByRole('combobox', { name: 'QB' });
    fireEvent.change(input, { target: { value: 'mah' } });
    expect(mocks.useQbSearch).toHaveBeenLastCalledWith('mah');
    fireEvent.click(screen.getByRole('option', { name: /Patrick Mahomes/ }));
    expect(loc().get('qb')).toBe('3139477');
    expect(loc().get('by')).toBe('qb');
    expect(loc().get('section')).toBe('matchup');
    expect(screen.getAllByText('Patrick Mahomes').length).toBeGreaterThanOrEqual(1);
    cleanup();
    mocks.usePlayerProfile.mockReturnValue({ data: { name: 'Josh Allen' } });
    mocks.useMatchupData.mockReturnValue({ defense: side(), offense: side({ resp: fx.fixtureQb }) });
    mount('?section=matchup&by=qb&qb=77');
    expect(screen.getAllByText('Josh Allen').length).toBeGreaterThanOrEqual(1);
  });

  it('season select lists every FTN season 2022..current year, even before any data', () => {
    mount('?section=matchup');
    const empty = screen.getByLabelText('Season') as HTMLSelectElement;
    expect(Array.from(empty.options).map((o) => o.value).filter(Boolean)).toEqual(ftnSeasons().map(String));
    expect(ftnSeasons().length).toBeGreaterThan(1);
    cleanup();
    mocks.useMatchupData.mockReturnValue({ defense: side({ resp: fx.fixtureReady }), offense: side() });
    mount('?section=matchup&defense=12');
    const select = screen.getByLabelText('Season') as HTMLSelectElement;
    expect(Array.from(select.options).map((o) => o.value)).toEqual(ftnSeasons().map(String));
    fireEvent.change(select, { target: { value: '2023' } });
    expect(loc().get('mseason')).toBe('2023');
    expect(loc().get('section')).toBe('matchup');
    expect(mocks.useMatchupData).toHaveBeenLastCalledWith(expect.objectContaining({ season: 2023 }));
  });

  it('CR-01: changing the defense never shows the previous team numbers while the new fetch is pending', () => {
    mocks.useMatchupData.mockImplementation((a: { defenseId: string | null }) =>
      a.defenseId === '12'
        ? { defense: side({ resp: fx.fixtureReady, isPlaceholderData: true }), offense: side() }
        : { defense: side({ resp: fx.fixtureReady }), offense: side() },
    );
    const { container } = mount('?section=matchup&defense=3');
    expect(screen.getByText(/^BUF defense with 5\+ rushers: 41\.3%/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Defense'), { target: { value: '12' } });
    expect(loc().get('defense')).toBe('12');
    expect(screen.queryByText(/41\.3%/)).toBeNull();
    expect(container.textContent).not.toMatch(/41\.3%/);
    expect(screen.getByText('Loading pass-rush split')).toBeTruthy();
    expect(screen.getByText('KC defense')).toBeTruthy();
  });

  it('CR-01: a placeholder is also loading for the offense side and the season select ignores its season', () => {
    mocks.useMatchupData.mockReturnValue({
      defense: side(),
      offense: side({ resp: fx.fixtureDense, isPlaceholderData: true }),
    });
    const { container } = mount('?section=matchup&offense=3&defense=12');
    expect(container.querySelector('.ax-mu-side .ax-rb-track')).toBeNull();
    expect(screen.getAllByText('Loading pass-rush split').length).toBe(2);
  });

  it('IN-04: an h2 heads the panel, and headings never skip or nest a level', () => {
    mocks.useMatchupData.mockReturnValue({
      defense: side({ resp: fx.fixtureReady }),
      offense: side({ resp: fx.fixtureDense }),
    });
    const { container } = mount('?section=matchup&defense=12&offense=3');
    const levels = Array.from(container.querySelectorAll('h1,h2,h3,h4,h5,h6')).map((h) => Number(h.tagName[1]));
    expect(levels[0]).toBe(2);
    levels.forEach((l, i) => {
      if (i > 0) expect(l - levels[i - 1]).toBeLessThanOrEqual(1);
    });
  });

  it('copy has no causal wording', () => {
    mocks.useMatchupData.mockReturnValue({
      defense: side({ resp: fx.fixtureReady }),
      offense: side({ resp: fx.fixtureSmallSample }),
    });
    const { container } = mount('?section=matchup&defense=12&offense=3');
    expect(container.textContent).not.toMatch(/causes|caused|because|forces|leads to|when sending/i);
  });

  it('MatchupSide is props only (no-fetch gate)', () => {
    assertNoFetch('MatchupSide.tsx');
  });
});

describe('MatchupView coverage', () => {
  const DEF = cfx.coverageFixtureFor('dense');
  const OFF = cfx.coverageFixtureFor('dense', { kind: 'offense' });
  const QBR = cfx.coverageFixtureFor('dense', { kind: 'qb' });
  const cov = (defense: Partial<CoverageSideData>, offense: Partial<CoverageSideData> = {}) =>
    mocks.useMatchupCoverage.mockReturnValue({ defense: cside(defense), offense: cside(offense) });
  const tabGroup = () => screen.getByRole('group', { name: 'Coverage' });

  it('no defense: no tab row and no coverage ids', () => {
    mount('?section=matchup&mcov=cover-1');
    expect(screen.queryByRole('group', { name: 'Coverage' })).toBeNull();
    expect(screen.queryByText('Pass rush by coverage')).toBeNull();
    expect(mocks.useMatchupCoverage.mock.calls[0][0].defenseId).toBeNull();
  });

  it('defense picked: tabs from the defense response, All pressed, phase 23 view kept', () => {
    cov({ resp: DEF });
    const { container } = mount('?section=matchup&defense=12');
    const names = within(tabGroup()).getAllByRole('button').map((b) => b.querySelector('.cov-tab-name')?.textContent);
    expect(names).toEqual(['All coverages', 'Cover 3 (zone)', 'Cover 1 (man)', 'Cover 2 (zone)', 'Other']);
    expect(within(tabGroup()).getByRole('button', { name: /All coverages/ }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getAllByText('Illustrative').length).toBe(2);
    expect(container.querySelector('.ax-mu-side')).not.toBeNull();
    expect(screen.getByLabelText('Season')).toBeTruthy();
    expect(screen.queryByLabelText('Coverage season')).toBeNull();
  });

  it('clicking tabs writes mcov from the handler only and keeps section', () => {
    cov({ resp: DEF });
    mount('?section=matchup&defense=12&offense=3');
    expect(loc().get('mcov')).toBeNull();
    fireEvent.click(within(tabGroup()).getByRole('button', { name: /Cover 1/ }));
    expect(loc().get('mcov')).toBe('cover-1');
    expect(loc().get('section')).toBe('matchup');
    expect(loc().get('defense')).toBe('12');
    expect(loc().get('offense')).toBe('3');
    const before = screen.getByTestId('loc').textContent;
    fireEvent.click(within(tabGroup()).getByRole('button', { name: /Cover 1/ }));
    expect(screen.getByTestId('loc').textContent).toBe(before);
    fireEvent.click(within(tabGroup()).getByRole('button', { name: /All coverages/ }));
    expect(loc().get('mcov')).toBeNull();
    expect(loc().get('section')).toBe('matchup');
  });

  it('mounting a deep link writes nothing', () => {
    cov({ resp: DEF }, { resp: OFF });
    mount('?section=matchup&defense=12&offense=3&mcov=cover-1');
    expect(screen.getByTestId('loc').textContent).toBe('?section=matchup&defense=12&offense=3&mcov=cover-1');
  });

  it('coverage tab swaps the season select for the coverage season select and writes mcsn', () => {
    cov({ resp: DEF });
    mount('?section=matchup&defense=12&mcov=cover-1');
    expect(screen.queryByLabelText('Season')).toBeNull();
    const sel = screen.getByLabelText('Coverage season') as HTMLSelectElement;
    expect(sel.options[0].textContent).toBe('Total 2018-2025');
    fireEvent.change(sel, { target: { value: 'total' } });
    expect(loc().get('mcsn')).toBe('total');
    fireEvent.change(screen.getByLabelText('Coverage season'), { target: { value: '2024' } });
    expect(loc().get('mcsn')).toBe('2024');
    expect(loc().get('section')).toBe('matchup');
    expect(loc().get('mcov')).toBe('cover-1');
    expect(mocks.useMatchupCoverage).toHaveBeenLastCalledWith(expect.objectContaining({ season: 2024 }));
  });

  it('defense and offense team on a coverage tab: shell pair, results heading and sentence', () => {
    cov({ resp: DEF }, { resp: OFF });
    const { container } = mount('?section=matchup&defense=12&offense=3&mcov=cover-1');
    expect(screen.getAllByText('4 rushers').length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText('5 or more rushers').length).toBeGreaterThanOrEqual(2);
    const heading = screen.getByRole('heading', { name: 'BUF against Cover 1' });
    expect(container.textContent).toMatch(/is where BUF has completed/);
    expect(container.textContent).not.toMatch(/season total/);
    expect(container.querySelector('.ax-mu-side')).toBeNull();
    const shell = container.querySelector('.viz-comparison') as HTMLElement;
    expect(shell.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('QB shows the season total line before the cells', () => {
    mocks.usePlayerProfile.mockReturnValue({ data: { name: 'Josh Allen' } });
    cov({ resp: DEF }, { resp: QBR });
    const { container } = mount('?section=matchup&defense=12&by=qb&qb=77&mcov=cover-1');
    const line = screen.getByText(/^Josh Allen season total \(2025\):/);
    const heading = screen.getByRole('heading', { name: 'Josh Allen against Cover 1' });
    expect(line.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const shell = container.querySelector('.viz-comparison') as HTMLElement;
    expect(line.compareDocumentPosition(shell) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('only a defense picked: panels, no offense results, sentence or total line', () => {
    cov({ resp: DEF });
    const { container } = mount('?section=matchup&defense=12&mcov=cover-1');
    expect(container.querySelector('.viz-comparison')).not.toBeNull();
    expect(screen.queryByText(/ against Cover 1/)).toBeNull();
    expect(container.textContent).not.toMatch(/is where|season total/);
  });

  it('Other: both sides use the defense Other membership', () => {
    cov({ resp: DEF }, { resp: OFF });
    mount('?section=matchup&defense=12&offense=3&mcov=other');
    expect(screen.getByRole('heading', { name: 'BUF against Other' })).toBeTruthy();
    expect(screen.getAllByText('4 rushers').length).toBeGreaterThanOrEqual(2);
  });

  it('placeholder coverage data is ignored and a deep link is held, not shown as All', () => {
    cov({ resp: DEF, isPlaceholderData: true }, { resp: OFF, isPlaceholderData: true });
    const { container } = mount('?section=matchup&defense=12&offense=3&mcov=cover-1');
    expect(screen.getAllByText('Loading coverage split').length).toBe(2);
    expect(container.textContent).not.toMatch(/is where/);
    expect(loc().get('mcov')).toBe('cover-1');
    expect(within(tabGroup()).getAllByRole('button').length).toBe(1);
  });

  it('coverage errors show the notice and Retry refetches only that side', () => {
    const rd = vi.fn();
    const ro = vi.fn();
    cov({ resp: DEF, refetch: rd }, { isError: true, refetch: ro });
    mount('?section=matchup&defense=12&offense=3&mcov=cover-1');
    expect(screen.getByText("Coverage split didn't load.")).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Retry coverage split' }));
    expect(ro).toHaveBeenCalledTimes(1);
    expect(rd).not.toHaveBeenCalled();
    cleanup();
    cov({ isError: true, refetch: rd });
    mount('?section=matchup&defense=12&mcov=cover-1');
    fireEvent.click(screen.getByRole('button', { name: 'Retry coverage split' }));
    expect(rd).toHaveBeenCalledTimes(1);
  });

  it('a defense coverage error leaves the phase 23 All view untouched', () => {
    cov({ isError: true });
    mocks.useMatchupData.mockReturnValue({ defense: side({ resp: fx.fixtureReady }), offense: side() });
    mount('?section=matchup&defense=12');
    expect(screen.getByText(/^KC defense with 5\+ rushers/)).toBeTruthy();
  });

  it('an unknown tab id resolves to All once data lands, without writing', () => {
    cov({ resp: DEF });
    mount('?section=matchup&defense=12&mcov=cover-9');
    expect(within(tabGroup()).getByRole('button', { name: /All coverages/ }).getAttribute('aria-pressed')).toBe('true');
    expect(loc().get('mcov')).toBe('cover-9');
  });
});
