import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { RateBars } from './RateBars';
import { QbCombobox } from './QbCombobox';
import { assertNoFetch } from './noFetchGate';
import type { PlayerSearchHit } from '../../../api/client';

afterEach(cleanup);

const hit = (id: string, name: string): PlayerSearchHit => ({
  espn_id: id,
  sport: 'nfl',
  name,
  position_abbr: 'QB',
  current_team_abbr: 'KC',
  headshot_url: null,
});

describe('RateBars', () => {
  it('fixed 0 to 100 axis, fill width and league tick', () => {
    const { container } = render(
      <RateBars label="5+" rate={0.648} rateText="64.8%" leagueRate={0.61} vsLeaguePts="+3.8 pts" />,
    );
    const track = container.querySelector('.ax-rb-track') as HTMLElement;
    expect(track.getAttribute('data-axis-min')).toBe('0');
    expect(track.getAttribute('data-axis-max')).toBe('100');
    expect((container.querySelector('.ax-rb-fill') as HTMLElement).style.width).toBe('64.8%');
    expect((container.querySelector('.ax-rb-tick') as HTMLElement).style.left).toBe('61%');
  });

  it('null rate: no fill, em dash and sr-only text', () => {
    const { container } = render(
      <RateBars label="4" rate={null} rateText={null} leagueRate={0.61} vsLeaguePts={null} />,
    );
    expect(container.querySelector('.ax-rb-fill')).toBeNull();
    expect(container.querySelector('.ax-rb-diff')).toBeNull();
    expect(container.textContent).toContain('—');
    expect(screen.getAllByText('not available').length).toBeGreaterThanOrEqual(1);
  });

  it('difference bar: symmetric axis, neutral class, signed text', () => {
    const a = render(
      <RateBars label="5+" rate={0.4} rateText="40.0%" leagueRate={0.6} vsLeaguePts="-20.0 pts" />,
    );
    const diffTrack = a.container.querySelector('.ax-rb-track--diff') as HTMLElement;
    expect(diffTrack.getAttribute('data-axis-min')).toBe('-50');
    expect(diffTrack.getAttribute('data-axis-max')).toBe('50');
    const bar = a.container.querySelector('.ax-rb-diff') as HTMLElement;
    expect(bar.style.left).toBe('30%');
    expect(bar.style.width).toBe('20%');
    expect(screen.getByText('-20.0 pts')).toBeTruthy();
    expect(a.container.innerHTML).not.toMatch(/class="[^"]*(red|green)/);
    cleanup();
    const b = render(
      <RateBars label="4" rate={0.7} rateText="70.0%" leagueRate={0.6} vsLeaguePts="+10.0 pts" />,
    );
    const pos = b.container.querySelector('.ax-rb-diff') as HTMLElement;
    expect(pos.style.left).toBe('50%');
    expect(pos.style.width).toBe('10%');
    expect(
      (b.container.querySelector('.ax-rb-track--diff') as HTMLElement).getAttribute('data-axis-max'),
    ).toBe('50');
  });
});

describe('QbCombobox', () => {
  const base = {
    label: 'QB',
    placeholder: 'Search a QB',
    query: 'ma',
    onQueryChange: () => {},
    loading: false,
    selectedName: null,
  };

  it('ARIA roles and keyboard', () => {
    const onSelect = vi.fn();
    const results = [hit('1', 'Pat M'), hit('2', 'Pat N')];
    render(<QbCombobox {...base} results={results} onSelect={onSelect} />);
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    expect(input.getAttribute('aria-expanded')).toBe('true');
    expect(input.getAttribute('aria-controls')).toBe(screen.getByRole('listbox').id);
    expect(screen.getAllByRole('option').length).toBe(2);
    const opts = screen.getAllByRole('option');
    expect(input.getAttribute('aria-activedescendant')).toBe(opts[0].id);
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(input.getAttribute('aria-activedescendant')).toBe(opts[1].id);
    fireEvent.keyDown(input, { key: 'ArrowUp' });
    expect(input.getAttribute('aria-activedescendant')).toBe(opts[0].id);
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onSelect).toHaveBeenCalledWith(results[1]);
  });

  it('Escape closes the listbox and selects nothing', () => {
    const onSelect = vi.fn();
    render(<QbCombobox {...base} results={[hit('1', 'Pat M')]} onSelect={onSelect} />);
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    expect(input.getAttribute('aria-expanded')).toBe('true');
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(input.getAttribute('aria-expanded')).toBe('false');
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('WR-01: blur and outside click close the list; option click and keyboard still select', () => {
    const onSelect = vi.fn();
    const results = [hit('1', 'Pat M'), hit('2', 'Pat N')];
    render(
      <div>
        <QbCombobox {...base} results={results} onSelect={onSelect} />
        <button type="button">elsewhere</button>
      </div>,
    );
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    expect(input.getAttribute('aria-expanded')).toBe('true');
    fireEvent.blur(input);
    expect(input.getAttribute('aria-expanded')).toBe('false');
    // re-open by focus; mousedown on an option is prevented so the input keeps focus and the click selects
    fireEvent.focus(input);
    const opt = screen.getAllByRole('option')[1];
    expect(fireEvent.mouseDown(opt)).toBe(false);
    fireEvent.click(opt);
    expect(onSelect).toHaveBeenCalledWith(results[1]);
    // keyboard selection while focused still works
    fireEvent.focus(input);
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onSelect).toHaveBeenLastCalledWith(results[0]);
  });

  it('WR-02: status text is a live region outside the listbox, and the active index clamps when results shrink', () => {
    const onSelect = vi.fn();
    const three = [hit('1', 'Pat A'), hit('2', 'Pat B'), hit('3', 'Pat C')];
    const { rerender } = render(<QbCombobox {...base} results={[]} loading onSelect={onSelect} />);
    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    const status = screen.getByRole('status');
    expect(status.textContent).toBe('Searching...');
    expect(screen.getByRole('listbox', { hidden: true }).contains(status)).toBe(false);
    rerender(<QbCombobox {...base} results={[]} loading={false} onSelect={onSelect} />);
    expect(screen.getByRole('status').textContent).toBe('No quarterbacks in the top results. Try a fuller name.');
    expect(screen.getByRole('listbox', { hidden: true }).querySelector('li:not([role="option"])')).toBeNull();
    rerender(<QbCombobox {...base} results={three} onSelect={onSelect} />);
    expect(screen.queryByRole('status')).toBeNull();
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    fireEvent.keyDown(input, { key: 'ArrowDown' });
    expect(input.getAttribute('aria-activedescendant')).toBe(screen.getAllByRole('option')[2].id);
    rerender(<QbCombobox {...base} results={[three[0]]} onSelect={onSelect} />);
    const only = screen.getByRole('option');
    expect(input.getAttribute('aria-activedescendant')).toBe(only.id);
    expect(only.getAttribute('aria-selected')).toBe('true');
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onSelect).toHaveBeenCalledWith(three[0]);
  });

  it('props only: renders results, reports typing, loading, placeholder, selected name', () => {
    const onQueryChange = vi.fn();
    const { rerender } = render(
      <QbCombobox {...base} query="" results={[]} onSelect={() => {}} onQueryChange={onQueryChange} />,
    );
    const input = screen.getByRole('combobox') as HTMLInputElement;
    expect(input.placeholder).toBe('Search a QB');
    fireEvent.change(input, { target: { value: 'mah' } });
    expect(onQueryChange).toHaveBeenCalledWith('mah');
    rerender(
      <QbCombobox {...base} query="mah" results={[]} loading onSelect={() => {}} onQueryChange={onQueryChange} />,
    );
    expect(screen.getByText('Searching...')).toBeTruthy();
    rerender(
      <QbCombobox
        {...base}
        query=""
        results={[]}
        selectedName="Patrick Mahomes"
        onSelect={() => {}}
        onQueryChange={onQueryChange}
      />,
    );
    expect(screen.getByText('Patrick Mahomes')).toBeTruthy();
  });
});

describe('no-fetch gate', () => {
  it('QbCombobox and RateBars import no hooks, react-query or api (type-only allow-list)', () => {
    assertNoFetch('QbCombobox.tsx');
    assertNoFetch('RateBars.tsx');
  });
});
