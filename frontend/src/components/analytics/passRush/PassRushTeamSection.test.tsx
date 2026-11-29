import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import * as fx from '../../../dev-fixtures/passRushFixtures';
import type { TendenciesBlock, TendencyRow } from '../../../api/nflAnalytics';

const hook = vi.fn();
vi.mock('../../../hooks/useNflSpatial', () => ({
  useTeamPassRush: (...a: unknown[]) => hook(...a),
}));

import { PassRushTeamSection } from './PassRushTeamSection';
import { AxTendencies } from '../AxTendencies';
import { parsePrs, writePrs } from './prsParam';

const ok = (data: unknown) => ({ data, isError: false, isPending: false, refetch: vi.fn() });

beforeEach(() => {
  hook.mockReset();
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
    onSeason={() => {}}
    {...over}
  />
);

describe('PassRushTeamSection', () => {
  it('calls the hook with side and null season, renders the ready block', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    render(section());
    expect(hook).toHaveBeenCalledWith('12', { season: null, side: 'defense' });
    expect(screen.getByRole('heading', { name: 'Pass rush: 4 vs 5+' })).toBeTruthy();
  });

  it('side toggle calls onSide with offense', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const onSide = vi.fn();
    const { rerender } = render(section({ onSide }));
    fireEvent.click(screen.getByRole('button', { name: 'Offense faced' }));
    expect(onSide).toHaveBeenCalledWith('offense');
    rerender(section({ onSide, side: 'offense' }));
    expect(hook).toHaveBeenLastCalledWith('12', { season: null, side: 'offense' });
  });

  it('season select lists 2022..max, defaults to the response season, reports changes', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const onSeason = vi.fn();
    render(section({ onSeason }));
    const sel = screen.getByLabelText('Season') as HTMLSelectElement;
    expect(Array.from(sel.options).map((o) => o.value)).toEqual(['2022', '2023', '2024', '2025']);
    expect(sel.value).toBe('2025');
    fireEvent.change(sel, { target: { value: '2023' } });
    expect(onSeason).toHaveBeenCalledWith(2023);
  });

  it('pre-FTN season shows the not-charted copy and keeps the season select', () => {
    hook.mockReturnValue(ok(fx.fixturePreFtn));
    render(section({ seasonParam: 2019 }));
    expect(screen.getByText('Rusher counts are charted from 2022.')).toBeTruthy();
    const sel = screen.getByLabelText('Season') as HTMLSelectElement;
    expect(sel.value).toBe('2019');
  });

  it('CR-01: a placeholder response (other side or season) renders loading, never the old numbers', () => {
    hook.mockReturnValue(ok(fx.fixtureReady));
    const { container, rerender } = render(section());
    expect(container.textContent).toMatch(/41\.3%|completions allowed/);
    hook.mockReturnValue({ ...ok(fx.fixtureReady), isPlaceholderData: true });
    rerender(section({ side: 'offense' }));
    expect(screen.getByText('Loading pass-rush split')).toBeTruthy();
    expect(container.textContent).not.toMatch(/%/);
    expect(screen.queryByRole('heading', { name: 'Pass rush: 4 vs 5+' })).toBeNull();
    // the season control stays usable while loading
    expect((screen.getByLabelText('Season') as HTMLSelectElement).options.length).toBeGreaterThan(1);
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
    expect(src).toContain('<PassRushTeamSection');
    expect(src).toContain('parsePrs(params)');
    expect(src).toContain('writePrs(params, setParams');
    expect(src).toMatch(/teamId=\{String\(data\.team\.id\)\}/);
    expect(src).toMatch(/teamAbbr=\{data\.team\.abbr\}/);
  });
});
