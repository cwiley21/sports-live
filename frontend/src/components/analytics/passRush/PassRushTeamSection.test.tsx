import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, within } from '@testing-library/react';
import { MemoryRouter, useLocation, useSearchParams } from 'react-router-dom';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import * as fx from '../../../dev-fixtures/passRushFixtures';
import type { TendenciesBlock, TendencyRow } from '../../../api/nflAnalytics';

const hook = vi.fn();
const covHook = vi.fn();
vi.mock('../../../hooks/useNflSpatial', () => ({
  useTeamPassRush: (...a: unknown[]) => hook(...a),
  useTeamCoverageRush: (...a: unknown[]) => covHook(...a),
}));

import { PassRushTeamSection } from './PassRushTeamSection';
import { AxTendencies } from '../AxTendencies';
import { parsePrs, writePrs } from './prsParam';
import { parseCov, parseCsn, writeCov, writeCsn } from './coverageParam';
import { coverageFixtureFor } from '../../../dev-fixtures/coverageFixtures';

const ok = (data: unknown) => ({ data, isError: false, isPending: false, refetch: vi.fn() });

beforeEach(() => {
  hook.mockReset();
  covHook.mockReset();
  covHook.mockReturnValue(ok(coverageFixtureFor('dense')));
  window.matchMedia = ((q: string) => ({
    matches: false,
    media: q,
    addEventListener: () => {},
    removeEventListener: () => {},
  })) as unknown as typeof window.matchMedia;
});
afterEach(cleanup);

const section = (over: Partial<Parameters<typeof PassRushTeamSection>[0]> = {}) => (
  <PassRushTeamSection
    teamId="12"
    teamAbbr="KC"
    side="defense"
    onSide={() => {}}
    seasonParam={null}
    coverageParam="all"
    onCoverage={() => {}}
    coverageSeason={null}
    onCoverageSeason={() => {}}
    {...over}
  />
);

describe('PassRushTeamSection', () => {
  it('calls both hooks with side and null season, renders the card and the All pair', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    render(section());
    expect(hook).toHaveBeenCalledWith('12', { season: null, side: 'defense' });
    expect(covHook).toHaveBeenCalledWith('12', { season: null, side: 'defense' });
    expect(screen.getByRole('heading', { name: 'Pass rush by coverage' })).toBeTruthy();
    expect(screen.queryByRole('heading', { name: 'Pass rush: 4 vs 5+' })).toBeNull();
    expect(screen.getByRole('heading', { name: /^4 rushers/ })).toBeTruthy();
    expect(screen.getByRole('heading', { name: /^5 or more rushers/ })).toBeTruthy();
  });

  it('passes a total coverage season to the coverage hook', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    render(section({ coverageSeason: 'total' }));
    expect(covHook).toHaveBeenCalledWith('12', { season: 'total', side: 'defense' });
  });

  it('All coverages is pressed on open, other tabs follow the fixture, cov param selects a tab', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const { container, rerender } = render(section());
    const tabs = within(container.querySelector('.cov-tabs') as HTMLElement).getAllByRole('button');
    expect(tabs[0].textContent).toContain('All coverages');
    expect(tabs[0].getAttribute('aria-pressed')).toBe('true');
    expect(tabs.length).toBeGreaterThan(2);
    rerender(section({ coverageParam: 'cover-1' }));
    const after = within(container.querySelector('.cov-tabs') as HTMLElement).getAllByRole('button');
    expect(after.find((b) => b.getAttribute('aria-pressed') === 'true')?.textContent).toContain('Cover 1');
  });

  it('an unknown tab reads as All and the season picker is hidden on All', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    render(section({ coverageParam: 'bogus' }));
    expect(screen.queryByLabelText('Coverage season')).toBeNull();
    expect(screen.getByText('Season 2025')).toBeTruthy();
    expect(screen.queryByText(/in progress/)).toBeNull();
  });

  it('says in progress only when the served season is newer than the last completed one', () => {
    hook.mockReturnValue(ok({ ...fx.fixtureReady, season: 2026, last_completed_season: 2025 }));
    render(section());
    expect(screen.getByText('Current season (2026), in progress')).toBeTruthy();
  });

  it('a prs deep link labels the All header as a season', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    render(section({ seasonParam: 2025 }));
    expect(screen.getByText('Season 2025')).toBeTruthy();
  });

  it('tab click reports the id once; the pressed tab is inert; season select only on coverage tabs', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const onCoverage = vi.fn();
    const onCoverageSeason = vi.fn();
    const { rerender } = render(section({ onCoverage, onCoverageSeason }));
    fireEvent.click(screen.getByRole('button', { name: /All coverages/ }));
    expect(onCoverage).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: /Cover 1/ }));
    expect(onCoverage).toHaveBeenCalledTimes(1);
    expect(onCoverage).toHaveBeenCalledWith('cover-1');
    rerender(section({ onCoverage, onCoverageSeason, coverageParam: 'cover-1' }));
    const sel = screen.getByLabelText('Coverage season') as HTMLSelectElement;
    fireEvent.change(sel, { target: { value: 'total' } });
    expect(onCoverageSeason).toHaveBeenCalledWith('total');
    fireEvent.change(sel, { target: { value: '2024' } });
    expect(onCoverageSeason).toHaveBeenCalledWith(2024);
  });

  it('side toggle labels read Offense then Defense, never the old label', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const { container } = render(section());
    const labels = screen.getAllByRole('button').map((b) => b.textContent);
    expect(labels.indexOf('Offense')).toBeGreaterThanOrEqual(0);
    expect(labels.indexOf('Offense')).toBeLessThan(labels.indexOf('Defense'));
    expect(container.textContent).not.toContain(['Offense', 'faced'].join(' '));
  });

  it('shows the pass-rush-faced line only on the offense side, above the headline', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const { container, rerender } = render(section({ side: 'defense' }));
    expect(screen.queryByText('Pass rush faced by the offense')).toBeNull();
    rerender(section({ side: 'offense' }));
    const lines = Array.from(container.querySelectorAll('.fv-card-line')).map((n) => n.textContent ?? '');
    expect(lines[0]).toBe('Pass rush faced by the offense');
    expect(lines[1]).toMatch(/faced/);
  });

  it('side toggle calls onSide with offense', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const onSide = vi.fn();
    const { rerender } = render(section({ onSide }));
    fireEvent.click(screen.getByRole('button', { name: 'Offense' }));
    expect(onSide).toHaveBeenCalledWith('offense');
    rerender(section({ onSide, side: 'offense' }));
    expect(hook).toHaveBeenLastCalledWith('12', { season: null, side: 'offense' });
  });

  it('pre-FTN season shows the not-charted copy', () => {
    hook.mockReturnValue(ok(fx.fixturePreFtn));
    render(section({ seasonParam: 2019 }));
    expect(screen.getByText('Rusher counts are charted from 2022.')).toBeTruthy();
  });

  it('a fell_back payload shows the unpublished label on a coverage tab', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    covHook.mockReturnValue(ok(coverageFixtureFor('fallback')));
    render(section({ coverageParam: 'cover-1' }));
    expect(
      screen.getByText("Coverage for 2026 isn't published yet. Showing last completed season (2025)."),
    ).toBeTruthy();
  });

  it('coverage error shows retry while All keeps working', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const refetch = vi.fn();
    covHook.mockReturnValue({ data: undefined, isError: true, isPending: false, refetch });
    const { rerender } = render(section());
    expect(screen.getByRole('heading', { name: /^4 rushers/ })).toBeTruthy();
    rerender(section({ coverageParam: 'cover-1' }));
    expect(screen.getByText("Coverage split didn't load.")).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Retry coverage split' }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it('a placeholder coverage response is never rendered', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    covHook.mockReturnValue({ ...ok(coverageFixtureFor('dense')), isPlaceholderData: true });
    render(section({ coverageParam: 'cover-1' }));
    expect(screen.getByText('Loading coverage split')).toBeTruthy();
  });

  it('CR-01: a placeholder generic response renders loading, never the old numbers', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const { container, rerender } = render(section());
    expect(container.textContent).toMatch(/41\.3%|completions allowed/);
    hook.mockReturnValue({ ...ok(fx.fixtureReady), isPlaceholderData: true });
    rerender(section({ side: 'offense' }));
    expect(screen.getByText('Loading pass-rush split')).toBeTruthy();
    expect(screen.queryByRole('heading', { name: /^4 rushers/ })).toBeNull();
  });

  it('loading skeleton, then error with a working retry', () => {
    hook.mockReturnValue({ data: undefined, isError: false, isPending: true, refetch: vi.fn() });
    const { rerender } = render(section());
    expect(screen.getByText('Loading pass-rush split')).toBeTruthy();
    const refetch = vi.fn();
    hook.mockReturnValue({ data: undefined, isError: true, isPending: false, refetch });
    rerender(section());
    fireEvent.click(screen.getByRole('button', { name: 'Retry pass-rush split' }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it('the card is the single fv-card root and the component has no URL access', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const { container } = render(section());
    expect(container.querySelectorAll('.fv-card').length).toBe(1);
    const src = readFileSync(join(process.cwd(), 'src/components/analytics/passRush/PassRushTeamSection.tsx'), 'utf8');
    expect(src).not.toMatch(/setParams|useSearchParams|useEffect/);
  });
});

describe('cov / csn round trip through the router (page handler shape)', () => {
  function Harness({ onRender }: { onRender: () => void }) {
    const [params, setParams] = useSearchParams();
    const loc = useLocation();
    onRender();
    return (
      <>
        <output data-testid="search">{loc.search}</output>
        <PassRushTeamSection
          teamId="12"
          teamAbbr="KC"
          side="defense"
          onSide={() => {}}
          seasonParam={null}
          coverageParam={parseCov(params)}
          onCoverage={(id) => writeCov(params, setParams, id)}
          coverageSeason={parseCsn(params)}
          onCoverageSeason={(v) => writeCsn(params, setParams, v)}
        />
      </>
    );
  }

  it('writes cov and csn keeping section and side, removes cov on All, never navigates on re-render', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const tree = (
      <MemoryRouter initialEntries={['/team/12?section=style&side=def']}>
        <Harness onRender={() => {}} />
      </MemoryRouter>
    );
    const { rerender } = render(tree);
    const search = () => new URLSearchParams(screen.getByTestId('search').textContent ?? '');
    fireEvent.click(screen.getByRole('button', { name: /Cover 1/ }));
    expect(search().get('cov')).toBe('cover-1');
    expect(search().get('section')).toBe('style');
    expect(search().get('side')).toBe('def');
    fireEvent.change(screen.getByLabelText('Coverage season'), { target: { value: 'total' } });
    expect(search().get('csn')).toBe('total');
    expect(search().get('cov')).toBe('cover-1');
    fireEvent.click(screen.getByRole('button', { name: /All coverages/ }));
    expect(search().has('cov')).toBe(false);
    expect(search().get('section')).toBe('style');
    const before = screen.getByTestId('search').textContent;
    for (let i = 0; i < 5; i++) rerender(tree);
    expect(screen.getByTestId('search').textContent).toBe(before);
  });
});

const row = {
  key: 'pass_rate',
  label: 'Pass rate',
  side: 'offense',
  group: 'pace',
  status: 'usable',
  value: 0.6,
  format: 'pct',
  source: 'pbp',
  rank: 3,
  rank_of: 32,
  rank_order: 'desc',
} as unknown as TendencyRow;

const block = (rows: TendencyRow[]): TendenciesBlock => ({
  rows,
  stands_out: [],
  coverage: null,
  season_only_note: false,
  takeaways: { t7: null, t8: { offense: {}, defense: {} } },
});

const tendProps = (rows: TendencyRow[], extra = {}) => ({
  block: block(rows),
  teamNick: 'Chiefs',
  season: 2025,
  sideParam: null,
  grpParam: 'pace',
  onParams: vi.fn(),
  pinned: [],
  canPin: false,
  onTogglePin: () => {},
  highlightKey: null,
  onHighlight: () => {},
  onSelect: () => {},
  announce: () => {},
  window: 'season' as const,
  ...extra,
});

describe('AxTendencies renderPassRush slot', () => {
  it('passes the resolved side and routes onSide through onParams', () => {
    const props = tendProps([row]);
    const spy = vi.fn();
    render(
      <AxTendencies
        {...props}
        renderPassRush={({ side, onSide }) => {
          spy(side);
          return <button onClick={() => onSide('defense')}>slot</button>;
        }}
      />,
    );
    expect(spy).toHaveBeenCalledWith('offense');
    fireEvent.click(screen.getByText('slot'));
    expect(props.onParams).toHaveBeenCalledWith('def', 'pace');
  });

  it('renderFieldViews slot content appears and its onSide writes the shared side', () => {
    const props = tendProps([row]);
    render(
      <AxTendencies
        {...props}
        renderFieldViews={({ onSide }) => <button onClick={() => onSide('defense')}>fv slot</button>}
      />,
    );
    fireEvent.click(screen.getByText('fv slot'));
    expect(props.onParams).toHaveBeenCalledWith('def', 'pace');
  });

  it('renders field views with no usable rows (no tendencies block)', () => {
    const props = tendProps([]);
    render(<AxTendencies {...props} renderFieldViews={() => <p>fv content</p>} />);
    expect(screen.getByText('fv content')).toBeTruthy();
  });

  it('renders the slot with no usable rows, and nothing without the slot', () => {
    const props = tendProps([]);
    const { container, rerender } = render(<AxTendencies {...props} renderPassRush={() => <p>slot content</p>} />);
    expect(screen.getByText('slot content')).toBeTruthy();
    rerender(<AxTendencies {...props} />);
    expect(container.firstChild).toBeNull();
  });
});

describe('prs param', () => {
  it('parsePrs whitelists integers in range', () => {
    expect(parsePrs(new URLSearchParams('prs=2024'))).toBe(2024);
    expect(parsePrs(new URLSearchParams('prs=1999'))).toBeNull();
    expect(parsePrs(new URLSearchParams('prs=abc'))).toBeNull();
    expect(parsePrs(new URLSearchParams('prs=2024.5'))).toBeNull();
    expect(parsePrs(new URLSearchParams())).toBeNull();
  });

  it('writePrs only writes when different, order-insensitively', () => {
    const set = vi.fn();
    writePrs(new URLSearchParams('prs=2024&side=def'), set, 2024);
    writePrs(new URLSearchParams('side=def&prs=2024'), set, 2024);
    expect(set).not.toHaveBeenCalled();
    writePrs(new URLSearchParams('side=def&prs=2023'), set, 2024);
    expect(set).toHaveBeenCalledTimes(1);
    const [next, opts] = set.mock.calls[0];
    expect(opts).toEqual({ replace: true });
    expect((next as URLSearchParams).get('side')).toBe('def');
    expect((next as URLSearchParams).get('prs')).toBe('2024');
  });

  it('mounting the section never writes the URL, even across re-renders', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    let changes = 0;
    function Spy() {
      useLocation();
      changes += 1;
      return null;
    }
    const tree = (
      <MemoryRouter initialEntries={['/team/12?prs=2024']}>
        <Spy />
        {section({ seasonParam: 2024 })}
      </MemoryRouter>
    );
    const { rerender } = render(tree);
    const base = changes;
    for (let i = 0; i < 5; i++) rerender(tree);
    expect(changes - base).toBe(0);
  });

  it('TeamPage wires renderPassRush to PassRushTeamSection with the prs param', () => {
    const src = readFileSync(join(process.cwd(), 'src/pages/TeamPage.tsx'), 'utf8');
    expect(src).toContain('renderPassRush');
    expect(src).toContain('renderFieldViews');
    expect(src).toContain('<FieldViewTeamSection');
    expect(src).toContain('parseZsn(params)');
    expect(src).toContain('parseGsn(params)');
    // the no-tendencies branch renders the field views too
    expect(src).toMatch(/!data\.tendencies\) \{[\s\S]*?fieldViews\(side, onSide\)/);
    expect(src).toContain('<PassRushTeamSection');
    expect(src).toContain('parseCov(params)');
    expect(src).toContain('writeCov(params, setParams');
    expect(src).toContain('writeCsn(params, setParams');
    expect(src).toContain('coverageParam={c.covParam}');
    expect(src).toContain('parsePrs(params)');
    expect(src).not.toContain('writePrs');
    expect(src).toMatch(/teamId=\{String\(data\.team\.id\)\}/);
    expect(src).toMatch(/teamAbbr=\{data\.team\.abbr\}/);
  });
});
