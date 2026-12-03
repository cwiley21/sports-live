import { describe, it, expect } from 'vitest';
import type { ShotZone } from '../../api/nbaAnalytics';
import { pointsSummary, zoneTableRows } from './nbaPointsSummary';

const z = (zone: string, fga: number, fgm: number): ShotZone => ({
  zone,
  fga,
  fgm,
  pct: fga ? fgm / fga : 0,
  league_pct: null,
  delta: null,
});
const CAUSAL = /because|caused|led to|drove/i;

describe('pointsSummary', () => {
  it('names the subject, season, makes and misses', () => {
    const s = pointsSummary({ makes: 12, misses: 8, drawn: 20, total: 20, name: 'A Player', season: '2025-26' })!;
    expect(s).toContain('A Player');
    expect(s).toContain('2025-26');
    expect(s).toContain('12 makes');
    expect(s).toContain('8 misses');
    expect(s).not.toContain('showing');
  });

  it('states the cap when fewer shots are drawn than received', () => {
    const s = pointsSummary({ makes: 1500, misses: 1000, drawn: 2500, total: 3000, name: 'A', season: '2025-26' })!;
    expect(s).toContain('showing 2500 of 3000 shots');
  });

  it('returns null with no shots', () => {
    expect(pointsSummary({ makes: 0, misses: 0, drawn: 0, total: 0, name: 'A', season: 's' })).toBeNull();
  });

  it('is never causal', () => {
    const s = pointsSummary({ makes: 3, misses: 4, drawn: 7, total: 9, name: 'A', season: 's' })!;
    expect(s).not.toMatch(CAUSAL);
  });
});

describe('zoneTableRows', () => {
  it('returns one formatted row per zone in order', () => {
    const rows = zoneTableRows([z('Mid-Range', 100, 45), z('Left Corner 3', 30, 12)]);
    expect(rows).toEqual([
      { zone: 'Mid-Range', makes: '45', attempts: '100', fg: '45.0%' },
      { zone: 'Left Corner 3', makes: '12', attempts: '30', fg: '40.0%' },
    ]);
  });

  it('says Not recorded for a missing count instead of 0', () => {
    const bad = { ...z('Mid-Range', 10, 5), fga: null, fgm: undefined } as unknown as ShotZone;
    const [row] = zoneTableRows([bad]);
    expect(row.attempts).toBe('Not recorded');
    expect(row.makes).toBe('Not recorded');
    expect(row.fg).toBe('Not recorded');
  });

  it('keeps zone order and count', () => {
    const zones = [z('B', 1, 1), z('A', 2, 1), z('C', 0, 0)];
    const rows = zoneTableRows(zones);
    expect(rows.map((r) => r.zone)).toEqual(['B', 'A', 'C']);
    expect(rows.length).toBeLessThanOrEqual(zones.length);
  });

  it('is never causal', () => {
    expect(JSON.stringify(zoneTableRows([z('A', 5, 2)]))).not.toMatch(CAUSAL);
  });
});
