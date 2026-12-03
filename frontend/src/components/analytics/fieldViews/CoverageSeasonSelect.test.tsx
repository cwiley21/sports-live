import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { CoverageSeasonSelect } from './CoverageSeasonSelect';

afterEach(cleanup);

describe('CoverageSeasonSelect', () => {
  it('lists Total then seasons newest first', () => {
    render(<CoverageSeasonSelect id="s" seasons={[2018, 2025, 2020]} value="total" onChange={() => {}} />);
    const opts = screen.getAllByRole('option').map((o) => o.textContent);
    expect(opts).toEqual(['Total 2018-2025', '2025', '2020', '2018']);
    expect((screen.getByLabelText('Coverage season') as HTMLSelectElement).value).toBe('total');
  });
  it('reports total or an int', () => {
    const fn = vi.fn();
    render(<CoverageSeasonSelect id="s" seasons={[2024, 2025]} value={2025} onChange={fn} />);
    const sel = screen.getByLabelText('Coverage season');
    fireEvent.change(sel, { target: { value: 'total' } });
    expect(fn).toHaveBeenLastCalledWith('total');
    fireEvent.change(sel, { target: { value: '2024' } });
    expect(fn).toHaveBeenLastCalledWith(2024);
  });
  it('is disabled with no seasons', () => {
    render(<CoverageSeasonSelect id="s" seasons={[]} value={null} onChange={() => {}} />);
    expect((screen.getByLabelText('Coverage season') as HTMLSelectElement).disabled).toBe(true);
    expect(screen.queryAllByRole('option').filter((o) => o.textContent)).toHaveLength(0);
  });
});
