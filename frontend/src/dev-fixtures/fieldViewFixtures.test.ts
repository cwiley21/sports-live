import { describe, it, expect } from 'vitest';
import {
  driveFixtureFor,
  liveDriveFixture,
  routeFixtureFor,
  runGapFixtureFor,
  throwZoneFixtureFor,
  type FixtureState,
} from './fieldViewFixtures';
import { classifyDriveResult, driveRows, hashNote, runGapView, throwZoneView } from '../components/analytics/fieldViews/fieldViewModel';

const STATES: FixtureState[] = ['empty', 'sparse', 'dense'];

describe('fieldViewFixtures', () => {
  it.each(STATES)('throw zone fixture %s sums to its totals and feeds the model', (s) => {
    const f = throwZoneFixtureFor(s);
    expect(f.cells.reduce((a, c) => a + c.attempts, 0)).toBe(f.total.attempts);
    expect(f.cells.reduce((a, c) => a + c.completions, 0)).toBe(f.total.completions);
    expect(f.league.reduce((a, c) => a + c.attempts, 0)).toBe(f.league_total.attempts);
    const v = throwZoneView(f);
    expect(v.kind).toBe(s === 'empty' ? 'empty' : 'ready');
    if (s !== 'empty') {
      expect(f.cells.some((c) => c.lane === 'not_recorded')).toBe(true);
      expect(v.grid.reduce((a, c) => a + c.attempts, 0) + v.notRecorded).toBe(f.total.attempts);
    }
  });

  it('throw zone sparse has a small cell and a null league cell; dense has all 12 over 30', () => {
    const sparse = throwZoneView(throwZoneFixtureFor('sparse'));
    expect(sparse.smallCount).toBeGreaterThan(0);
    expect(sparse.grid.some((c) => c.diff === null)).toBe(true);
    const dense = throwZoneView(throwZoneFixtureFor('dense'));
    expect(dense.grid).toHaveLength(12);
    expect(dense.grid.every((c) => c.attempts > 30)).toBe(true);
  });

  it.each(STATES)('run gap fixture %s sums to its totals and feeds the model', (s) => {
    const f = runGapFixtureFor(s);
    expect(f.buckets).toHaveLength(10);
    expect(f.buckets.reduce((a, b) => a + b.carries, 0)).toBe(f.total.carries);
    expect(f.buckets.reduce((a, b) => a + b.yards, 0)).toBe(f.total.yards);
    expect(f.league.reduce((a, b) => a + b.carries, 0)).toBe(f.league_total.carries);
    const v = runGapView(f);
    expect(v.kind).toBe(s === 'empty' ? 'empty' : 'ready');
    if (s !== 'empty') expect(f.buckets.some((b) => b.key === 'not_recorded' && b.carries > 0)).toBe(true);
  });

  it('run gap charted and uncharted variants', () => {
    expect(hashNote(runGapFixtureFor('dense', true).charting).ballHash).toBe('L');
    const u = runGapFixtureFor('dense', false).charting!;
    expect(u.most_common_hash).toBeNull();
    expect(u.box_n).toBe(0);
    expect(hashNote(u).charted).toBe(false);
  });

  it.each(STATES)('drive fixture %s feeds the model', (s) => {
    const f = driveFixtureFor(s);
    expect(f.totals.drives).toBe(f.drives.length);
    const v = driveRows(f);
    expect(v.rows).toHaveLength(f.drives.length);
  });

  it('drive fixtures cover live, opp touchdown and uncharted rows', () => {
    const live = liveDriveFixture();
    expect(live.live).toBe(true);
    expect(live.live_verified).toBe(false);
    const dense = driveFixtureFor('dense');
    expect(dense.drives.some((d) => classifyDriveResult(d.result).detail === 'Turnover, returned for TD')).toBe(true);
    expect(driveRows(driveFixtureFor('sparse')).rows.some((r) => !r.charted)).toBe(true);
  });

  it.each(STATES)('route fixture %s sums to its totals', (s) => {
    const f = routeFixtureFor(s);
    expect(f.routes.reduce((a, r) => a + r.targets, 0)).toBe(f.total!.targets);
    expect(f.routes.reduce((a, r) => a + r.catches, 0)).toBe(f.total!.catches);
  });
});
