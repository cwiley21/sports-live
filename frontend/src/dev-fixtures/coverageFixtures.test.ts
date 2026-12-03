import { describe, it, expect } from 'vitest';
import { coverageFixtureAllShells, coverageFixtureFor, type CoverageFixtureState } from './coverageFixtures';

const sum = (xs: Array<number | null>) => xs.reduce<number>((s, x) => s + (x ?? 0), 0);

describe('coverageFixtures', () => {
  it('dense reconciles', () => {
    const r = coverageFixtureFor('dense');
    expect(r.coverages.map((c) => c.key)).toEqual([
      'cover-3', 'cover-1', 'cover-2', 'cover-4', '2-man', 'combo', 'prevent',
    ]);
    for (const c of r.coverages) {
      expect(sum(c.buckets.map((b) => b.dropbacks))).toBe(c.dropbacks);
      expect(sum(c.league_buckets.map((b) => b.dropbacks))).toBeGreaterThan(0);
    }
    expect(sum(r.coverages.map((c) => c.dropbacks)) + r.unlabelled_dropbacks).toBe(r.total.dropbacks);
    expect(Math.abs(sum(r.coverages.map((c) => c.usage_share)) - 1)).toBeLessThan(1e-9);
    expect(r.coverages.find((c) => c.key === 'cover-1')!.man_zone).toBe('man');
    expect(r.coverages.find((c) => c.key === 'cover-3')!.man_zone).toBe('zone');
    expect(r.coverages.some((c) => c.man_zone === null)).toBe(true);
  });

  it('league buckets reconcile with their own dropbacks', () => {
    const r = coverageFixtureFor('dense');
    for (const c of r.coverages) {
      const lg = sum(c.league_buckets.map((b) => b.dropbacks));
      expect(lg).toBeGreaterThan(c.dropbacks);
    }
  });

  it('states', () => {
    const e = coverageFixtureFor('empty');
    expect([e.labels_charted, e.available, e.coverages.length, e.total.dropbacks]).toEqual([true, true, 0, 0]);
    const s = coverageFixtureFor('sparse');
    expect(s.coverages.length).toBeGreaterThanOrEqual(2);
    expect(s.coverages.some((c) => c.dropbacks < 30)).toBe(true);
    expect(s.coverages.some((c) => c.buckets.some((b) => b.dropbacks === 0))).toBe(true);
    const f = coverageFixtureFor('fallback');
    expect([f.requested_season, f.season, f.fell_back]).toEqual([2026, 2025, true]);
    const n = coverageFixtureFor('not_charted');
    expect([n.season, n.labels_charted, n.available]).toEqual([2017, false, false]);
    expect(coverageFixtureFor('unavailable').available).toBe(false);
    const t = coverageFixtureFor('total');
    expect(t.scope).toBe('total');
    expect(t.season_range).toEqual({ from: 2018, to: 2025 });
    expect(t.source_note).toBeTruthy();
  });

  it('qb variant has sacks and interceptions', () => {
    const r = coverageFixtureFor('dense', { kind: 'qb' });
    expect(r.subject.kind).toBe('qb');
    expect(r.total.sacks).toBeGreaterThan(0);
    expect(r.league_total.interceptions).toBeGreaterThan(0);
  });

  it('carries no play, game or route keys', () => {
    const states: CoverageFixtureState[] = ['empty', 'sparse', 'dense', 'fallback', 'not_charted', 'unavailable', 'total'];
    for (const st of states) {
      const json = JSON.stringify(coverageFixtureFor(st));
      expect(json).not.toMatch(/play_id|game_id|route/);
    }
  });
});

describe('coverageFixtureAllShells', () => {
  const KEYS = ['cover-0', 'cover-1', 'cover-2', '2-man', 'cover-3', 'cover-4', 'cover-6', 'cover-9'];
  for (const state of ['empty', 'sparse', 'dense'] as const) {
    it(`${state} has all eight shells and reconciles`, () => {
      const r = coverageFixtureAllShells(state);
      expect(r.coverages.map((c) => c.key)).toEqual(KEYS);
      for (const c of r.coverages) {
        expect(sum(c.buckets.map((b) => b.dropbacks))).toBe(c.dropbacks);
        if (state === 'empty') expect(c.dropbacks).toBe(0);
        if (state === 'sparse') for (const b of c.buckets) expect(b.dropbacks!).toBeLessThan(30);
        if (state === 'dense') expect(c.dropbacks).toBeGreaterThan(100);
      }
      expect(sum(r.coverages.map((c) => c.dropbacks)) + r.unlabelled_dropbacks).toBe(r.total.dropbacks);
    });
  }
});
