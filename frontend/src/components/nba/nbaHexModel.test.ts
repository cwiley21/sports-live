import { describe, it, expect } from 'vitest';
import type { ShotPoint, ShotZone } from '../../api/nbaAnalytics';
import { prepareNbaShots } from '../../viz';
import { buildHexView, readoutFor, hexValueLine, type HexRow } from './nbaHexModel';

const zone = (name: string, league: number | null): ShotZone => ({
  zone: name,
  fga: 10,
  fgm: 4,
  pct: 0.4,
  league_pct: league,
  delta: null,
});
const ZONES = [zone('Restricted Area', 0.6), zone('Mid-Range', null), zone('Above the Break 3', 0.36)];

const pts: ShotPoint[] = [
  { x: 0, y: 0, made: true },
  { x: 5, y: 3, made: false },
  { x: 0, y: 0, made: true },
  { x: 100, y: 100, made: false },
  { x: 230, y: 50, made: true },
  { x: 9000, y: 9000, made: true }, // out of court
  { x: Number.NaN, y: 0, made: true }, // invalid
  { x: 0, y: -500, made: true }, // behind the baseline
];

describe('buildHexView', () => {
  it('bin count sum equals prepareNbaShots(points).drawn.length with some points dropped', () => {
    const view = buildHexView(ZONES, pts);
    const drawn = prepareNbaShots(pts).drawn.length;
    expect(drawn).toBeLessThan(pts.length);
    expect(view.bins.reduce((s, b) => s + b.fga, 0)).toBe(drawn);
    expect(view.drawn).toBe(drawn);
    expect(view.dropped).toBeGreaterThan(0);
  });

  it('sorts rows by shots descending, ties by key, with area text', () => {
    const { rows } = buildHexView(ZONES, pts);
    for (let i = 1; i < rows.length; i += 1) {
      const a = rows[i - 1];
      const b = rows[i];
      expect(a.shots > b.shots || (a.shots === b.shots && a.key < b.key)).toBe(true);
    }
    expect(rows[0].area).toMatch(/^.+, \d+ ft$/);
  });

  it('sizeMax overrides nmax', () => {
    expect(buildHexView(ZONES, pts, 77).nmax).toBe(77);
    expect(buildHexView(ZONES, pts).nmax).toBeGreaterThan(0);
  });

  it('empty or undefined points give no bins', () => {
    expect(buildHexView(ZONES, undefined).rows).toEqual([]);
  });
});

const row = (over: Partial<HexRow>): HexRow => ({
  key: '0,0',
  area: 'Left Corner 3, 23 ft',
  zone: 'Left Corner 3',
  shots: 31,
  made: 14,
  fgPct: 14 / 31,
  leaguePct: 0.42,
  deltaPts: 3.1,
  small: false,
  ...over,
});

describe('readoutFor', () => {
  it('above, below and level', () => {
    expect(readoutFor(row({}))).toEqual([
      '▲ +3.1 pts vs league (zone)',
      'Left Corner 3, 23 ft. 14 of 31 made, 45.2%.',
      'Zone: Left Corner 3. League FG% for this zone, shared by every hex in it.',
    ]);
    expect(hexValueLine(row({ deltaPts: -2.3 }))).toBe('▼ -2.3 pts vs league (zone)');
    expect(hexValueLine(row({ deltaPts: 0.04 }))).toBe('0.0 pts, level with league');
    expect(hexValueLine(row({ deltaPts: -0.04 }))).toBe('0.0 pts, level with league');
    expect(hexValueLine(row({ deltaPts: 0 }))).toBe('0.0 pts, level with league');
    // 0.05 rounds up to 0.1, so it is a real gap with an arrow, not a level text.
    expect(hexValueLine(row({ deltaPts: 0.06 }))).toBe('▲ +0.1 pts vs league (zone)');
  });
  it('no league figure has no arrow', () => {
    const lines = readoutFor(row({ leaguePct: null, deltaPts: null }));
    expect(lines[0]).toBe('vs league (zone): —');
    expect(lines[2]).toBe('No league figure for this zone.');
    expect(lines.join(' ')).not.toMatch(/[▲▼]/);
  });
  it('small sample adds the sample line', () => {
    const lines = readoutFor(row({ shots: 5, made: 2, fgPct: 0.4, small: true }));
    expect(lines[lines.length - 1]).toBe('Small sample: 5 shots. Fewer than 20 shots, so this rate is unstable.');
  });
});
