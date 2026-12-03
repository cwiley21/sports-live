import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { CoverageStateNotice, CoverageNotes } from './CoverageStates';

afterEach(cleanup);

describe('CoverageStateNotice', () => {
  it('loading shows the sr-only label in a frame', () => {
    const { container } = render(<CoverageStateNotice state={{ kind: 'loading' }} />);
    expect(screen.getByText('Loading coverage split')).toBeTruthy();
    expect(container.querySelector('.ax-pr-frame')).toBeTruthy();
  });
  it('error is an alert with retry', () => {
    const fn = vi.fn();
    render(<CoverageStateNotice state={{ kind: 'error' }} onRetry={fn} />);
    expect(screen.getByRole('alert').textContent).toContain("Coverage split didn't load.");
    fireEvent.click(screen.getByRole('button', { name: 'Retry coverage split' }));
    expect(fn).toHaveBeenCalledTimes(1);
  });
  it.each(['not_charted', 'unavailable', 'empty'] as const)('%s renders its message', (kind) => {
    render(<CoverageStateNotice state={{ kind, message: `msg ${kind}` }} />);
    expect(screen.getByText(`msg ${kind}`)).toBeTruthy();
  });
});

describe('CoverageNotes', () => {
  const base = {
    fallbackNote: 'fallback',
    sourceNote: 'source',
    unlabelledNote: 'unlabelled',
    smallSampleFootnote: 'small',
    notShownFootnote: 'notshown',
    disclaimer: 'disclaimer',
    ftn: true,
  };
  it('renders in order with attribution', () => {
    const { container } = render(<CoverageNotes view={base} />);
    const text = container.textContent ?? '';
    const order = ['fallback', 'source', 'unlabelled', 'small', 'notshown', 'disclaimer', 'Coverage labels: nflverse participation.'];
    const idx = order.map((s) => text.indexOf(s));
    expect(idx.every((i) => i >= 0)).toBe(true);
    expect([...idx].sort((a, b) => a - b)).toEqual(idx);
    expect(text).toContain('Rusher counts: FTN Data (CC BY-SA 4.0) via nflverse.');
  });
  it('omits absent notes and attribution', () => {
    const { container } = render(
      <CoverageNotes
        view={{ ...base, fallbackNote: null, sourceNote: null, unlabelledNote: null, smallSampleFootnote: null, notShownFootnote: null, ftn: false }}
      />,
    );
    expect(container.querySelectorAll('p')).toHaveLength(1);
    expect(container.textContent).not.toContain('FTN');
  });
});
