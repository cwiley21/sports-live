import { describe, it, expect, vi } from 'vitest';
import { parseCov, parseCsn, writeCov, writeCsn } from './coverageParam';

const P = (s: string) => new URLSearchParams(s);

describe('parseCov', () => {
  it.each([[''], ['cov='], ['cov=ALL'], ['cov=x y'], [`cov=${'a'.repeat(40)}`], ['cov=../x']])(
    'defaults for %s',
    (q) => expect(parseCov(P(q))).toBe('all'),
  );
  it('defaults when absent', () => expect(parseCov(P('x=1'))).toBe('all'));
  it.each(['all', 'other', 'top2', 'cover-1', '2-man'])('keeps %s', (v) =>
    expect(parseCov(P(`cov=${v}`))).toBe(v),
  );
  it('reads a custom name', () => expect(parseCov(P('mcov=cover-3'), 'mcov')).toBe('cover-3'));
});

describe('parseCsn', () => {
  it('null when absent', () => expect(parseCsn(P(''))).toBeNull());
  it('total', () => expect(parseCsn(P('csn=total'))).toBe('total'));
  it('year', () => expect(parseCsn(P('csn=2024'))).toBe(2024));
  it.each(['20245', 'abcd', '1999', '2101'])('rejects %s', (v) =>
    expect(parseCsn(P(`csn=${v}`))).toBeNull(),
  );
  it('custom name', () => expect(parseCsn(P('mcsn=2022'), 'mcsn')).toBe(2022));
});

describe('writers', () => {
  it('writeCov keeps other params and replaces', () => {
    const set = vi.fn();
    writeCov(P('section=matchup'), set, 'cover-1');
    const [next, opts] = set.mock.calls[0];
    expect(next.get('section')).toBe('matchup');
    expect(next.get('cov')).toBe('cover-1');
    expect(opts).toEqual({ replace: true });
  });
  it('default deletes the key', () => {
    const set = vi.fn();
    writeCov(P('cov=other&a=1'), set, 'all');
    expect(set.mock.calls[0][0].has('cov')).toBe(false);
    expect(set.mock.calls[0][0].get('a')).toBe('1');
  });
  it('unchanged is not written, order-insensitive', () => {
    const set = vi.fn();
    writeCov(P('a=1&cov=other'), set, 'other');
    writeCov(P('a=1'), set, 'all');
    writeCsn(P('b=2&csn=2024'), set, 2024);
    writeCsn(P('b=2'), set, null);
    expect(set).not.toHaveBeenCalled();
  });
  it('writeCsn sets, deletes, and supports custom names', () => {
    const set = vi.fn();
    writeCsn(P('a=1'), set, 'total');
    expect(set.mock.calls[0][0].get('csn')).toBe('total');
    writeCsn(P('mcsn=2020'), set, null, 'mcsn');
    expect(set.mock.calls[1][0].has('mcsn')).toBe(false);
    writeCov(P(''), set, 'top1', 'mcov');
    expect(set.mock.calls[2][0].get('mcov')).toBe('top1');
  });
});
