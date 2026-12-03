import { describe, it, expect, vi } from 'vitest';
import { parseGsn, parseZsn, writeGsn, writeZsn } from './fieldViewParam';

const q = (s: string) => new URLSearchParams(s);

describe('fieldViewParam', () => {
  it('parses 4-digit seasons 2016..2100 only', () => {
    expect(parseZsn(q('zsn=2025'))).toBe(2025);
    expect(parseGsn(q('gsn=2016'))).toBe(2016);
    expect(parseGsn(q('gsn=2100'))).toBe(2100);
    for (const bad of ['zsn=2015', 'zsn=25', 'zsn=abc', 'zsn=2101', 'zsn=20.5', '']) {
      expect(parseZsn(q(bad))).toBeNull();
    }
    expect(parseGsn(q('zsn=2025'))).toBeNull();
  });

  it('writes with replace only when the value changed', () => {
    const set = vi.fn();
    writeZsn(q('tab=advanced'), set, 2024);
    expect(set).toHaveBeenCalledTimes(1);
    const [next, opts] = set.mock.calls[0];
    expect((next as URLSearchParams).get('zsn')).toBe('2024');
    expect((next as URLSearchParams).get('tab')).toBe('advanced');
    expect(opts).toEqual({ replace: true });

    const same = vi.fn();
    writeZsn(q('tab=advanced&zsn=2024'), same, 2024);
    writeGsn(q('gsn=2023'), same, 2023);
    expect(same).not.toHaveBeenCalled();

    const g = vi.fn();
    writeGsn(q('gsn=2023'), g, 2024);
    expect(g).toHaveBeenCalledTimes(1);
  });
});
