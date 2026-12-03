import { describe, it, expect, afterEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { HashBoxNote, ballSpotLateral } from './HashBoxNote';
import { FieldViewStateNotice } from './FieldViewStates';
import { hashNote } from './fieldViewModel';

afterEach(cleanup);

const charting = (over: Record<string, unknown> = {}) => ({
  hash_l: 100,
  hash_m: 40,
  hash_r: 72,
  most_common_hash: 'L' as const,
  hash_tied: false,
  box_avg: 6.4,
  box_n: 212,
  ...over,
});

describe('HashBoxNote', () => {
  it('charted hash and box lines, FTN line when ftn', () => {
    const { container } = render(<HashBoxNote note={hashNote(charting())} ftn />);
    expect(screen.getByText('Ball spot: most common charted hash (L).')).toBeTruthy();
    expect(screen.getByText('Average defenders in box: 6.4 (212 plays charted).')).toBeTruthy();
    expect(container.textContent).toContain('Charted fields: FTN Data (CC BY-SA 4.0) via nflverse.');
    expect(screen.queryByText('Illustrative')).toBeNull();
  });

  it('not charted shows the Illustrative badge and middle label', () => {
    const { container } = render(<HashBoxNote note={hashNote(null)} ftn={false} />);
    expect(screen.getByText('Illustrative')).toBeTruthy();
    expect(container.textContent).toContain('Ball spot: not charted');
    expect(screen.getByText('Illustrative: hash/box not charted.')).toBeTruthy();
    expect(container.textContent).not.toContain('FTN Data');
  });

  it('suppressed small-sample charting (all null) shows the illustrative state, no box line', () => {
    const suppressed = charting({
      hash_l: null, hash_m: null, hash_r: null, most_common_hash: null, hash_tied: false, box_avg: null, box_n: 0,
    });
    const note = hashNote(suppressed);
    expect(note).toMatchObject({ ballHash: null, charted: false, tied: false, boxText: null });
    const { container } = render(<HashBoxNote note={note} ftn={false} />);
    expect(screen.getByText('Illustrative')).toBeTruthy();
    expect(container.textContent).toContain('Ball spot: not charted');
    expect(container.textContent).not.toContain('Average defenders in box');
    expect(container.textContent).not.toContain('FTN Data');
  });

  it('tied hash is labelled as middle, attribution prop suppresses the FTN line', () => {
    const { container } = render(
      <HashBoxNote note={hashNote(charting({ hash_tied: true, most_common_hash: null }))} ftn attribution={false} />,
    );
    expect(container.textContent).toContain('Ball spot: hashes evenly split (middle shown).');
    expect(container.textContent).not.toContain('most common charted hash');
    expect(container.textContent).not.toContain('FTN Data');
  });

  it('ballSpotLateral maps hashes to yards from center', () => {
    expect(ballSpotLateral('M')).toBeCloseTo(0);
    expect(ballSpotLateral(null)).toBeCloseTo(0);
    expect(ballSpotLateral('L')).toBeLessThan(0);
    expect(ballSpotLateral('R')).toBeGreaterThan(0);
  });
});

describe('FieldViewStateNotice', () => {
  it('loading, error with retry, empty', () => {
    const { container, rerender } = render(<FieldViewStateNotice state={{ kind: 'loading' }} noun="throw zones" />);
    expect(container.textContent).toContain('Loading throw zones');
    expect(container.querySelector('[aria-busy="true"]')).toBeTruthy();
    const onRetry = vi.fn();
    rerender(<FieldViewStateNotice state={{ kind: 'error' }} noun="throw zones" onRetry={onRetry} />);
    expect(screen.getByRole('alert').textContent).toContain("Throw zones didn't load.");
    fireEvent.click(screen.getByRole('button', { name: 'Retry throw zones' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
    rerender(<FieldViewStateNotice state={{ kind: 'empty' }} noun="throw zones" subjectName="Justin Herbert" season={2025} />);
    expect(screen.getByText('No throw zones for this season.')).toBeTruthy();
    expect(container.textContent).toContain('Justin Herbert has no charted passes in 2025. Pick another season from the list.');
  });
});
