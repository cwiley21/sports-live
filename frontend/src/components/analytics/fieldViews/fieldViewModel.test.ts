import { describe, it, expect } from 'vitest';
import type {
  ChartingSummary,
  DriveChartResponse,
  DriveItem,
  GapBucket,
  GapBucketKey,
  RunGapsResponse,
  ThrowCell,
  ThrowZonesResponse,
} from '../../../api/nflAnalytics';
import {
  arrowWidth,
  classifyDriveResult,
  diffPts,
  driveRows,
  fieldViewRole,
  formatPts,
  hashNote,
  isSmallSample,
  routeSeasonPlan,
  runGapView,
  seasonProgressNote,
  throwZoneView,
} from './fieldViewModel';

const attribution = { nflverse: true, ngs: false, ftn: false, source_as_of: null };
const LANES = ['left', 'middle', 'right'] as const;
const DEPTHS = ['behind_los', 'short', 'intermediate', 'deep'] as const;

function cell(lane: ThrowCell['lane'], depth: ThrowCell['depth'], attempts: number, completions: number): ThrowCell {
  return {
    lane,
    depth,
    lane_label: lane,
    depth_label: depth,
    attempts,
    completions,
    completion_pct: attempts ? completions / attempts : null,
    epa_sum: 0,
    epa_per_attempt: attempts ? 0.1 : null,
  };
}

function zones(over: Partial<ThrowZonesResponse> = {}, subjectAtt = 40, subjectComp = 26): ThrowZonesResponse {
  const cells: ThrowCell[] = [];
  const league: ThrowCell[] = [];
  for (const l of LANES) for (const d of DEPTHS) {
    cells.push(cell(l, d, subjectAtt, subjectComp));
    league.push(cell(l, d, 1000, 600));
  }
  cells.push(cell('not_recorded', 'not_recorded', 7, 3));
  league.push(cell('not_recorded', 'not_recorded', 50, 20));
  const sum = (cs: ThrowCell[]) => ({
    attempts: cs.reduce((s, c) => s + c.attempts, 0),
    completions: cs.reduce((s, c) => s + c.completions, 0),
    epa_sum: 0,
  });
  return {
    subject: { kind: 'team', key: 'KC' },
    season: 2025,
    season_type: 'REG',
    seasons: [2025],
    available: true,
    last_completed_season: 2025,
    season_in_progress: false,
    season_games_scored: null,
    cells,
    total: sum(cells),
    league,
    league_total: sum(league),
    attribution,
    ...over,
  };
}

describe('diffPts / formatPts', () => {
  it('converts fractions to points and formats signed one decimal', () => {
    expect(diffPts(0.65, 0.61)).toBeCloseTo(4, 6);
    expect(formatPts(4)).toBe('+4.0 pts');
    expect(formatPts(-2.31)).toBe('-2.3 pts');
    expect(formatPts(0.04)).toBe('0.0 pts');
    expect(formatPts(diffPts(0.6231, 0.6462))).toBe('-2.3 pts');
  });
  it('null on either side gives null', () => {
    expect(diffPts(null, 0.5)).toBeNull();
    expect(diffPts(0.5, null)).toBeNull();
    expect(formatPts(null)).toBeNull();
  });
});

describe('isSmallSample', () => {
  it('flags under 10 and null', () => {
    expect(isSmallSample(9)).toBe(true);
    expect(isSmallSample(10)).toBe(false);
    expect(isSmallSample(null)).toBe(true);
  });
});

describe('throwZoneView', () => {
  it('builds a 3 x 4 grid with diffs vs the same league zone', () => {
    const v = throwZoneView(zones());
    expect(v.kind).toBe('ready');
    expect(v.grid).toHaveLength(12);
    expect(v.leagueGrid).toHaveLength(12);
    const c = v.grid[0];
    expect(c.diff).toBeCloseTo((26 / 40 - 0.6) * 100, 6);
    expect(c.tone).toBe('above');
    expect(c.diffText).toBe('+5.0 pts vs league');
    expect(v.grid.find((x) => x.band === 'behind_los')!.showExtras).toBe(false);
    expect(v.grid.find((x) => x.band === 'deep')!.showExtras).toBe(true);
  });
  it('counts not-recorded attempts so grid plus not recorded equals the total', () => {
    const r = zones();
    const v = throwZoneView(r);
    expect(v.notRecorded).toBe(7);
    expect(v.grid.reduce((s, c) => s + c.attempts, 0) + v.notRecorded).toBe(r.total.attempts);
    expect(v.notRecordedText).toBe('Not recorded: 7 attempts with no lane or air yards charted.');
  });
  it('league panel diff is the league zone vs the league overall rate', () => {
    const r = zones();
    r.league[0] = cell('left', 'behind_los', 1000, 700);
    r.league_total = { attempts: 12000, completions: 7200, epa_sum: 0 };
    const v = throwZoneView(r);
    expect(v.leagueGrid[0].diff).toBeCloseTo((0.7 - 0.6) * 100, 6);
    expect(v.leagueGrid[1].diff).toBeCloseTo(0, 6);
    expect(v.leagueGrid[1].tone).toBe('neutral');
  });
  it('flags small cells without hiding them, and null league gives a dash', () => {
    const r = zones({}, 9, 5);
    r.league[0] = { ...cell('left', 'behind_los', 0, 0) };
    const v = throwZoneView(r);
    expect(v.grid.every((c) => c.small)).toBe(true);
    expect(v.smallCount).toBe(12);
    expect(v.footnote).toContain('Fewer than 10');
    expect(v.grid[0].diff).toBeNull();
    expect(v.grid[0].diffText).toBe('— vs league');
  });
  it('zero attempts is empty; unavailable is unavailable', () => {
    expect(throwZoneView(zones({ total: { attempts: 0, completions: 0, epa_sum: 0 } })).kind).toBe('empty');
    expect(throwZoneView(zones({ available: false })).kind).toBe('unavailable');
  });
});

function bucket(key: GapBucketKey, carries: number, yards: number, success: number | null): GapBucket {
  return {
    key,
    label: key,
    location: null,
    gap: null,
    carries,
    yards,
    ypc: carries ? yards / carries : null,
    success_n: carries,
    success_pct: success,
  };
}

function gaps(): RunGapsResponse {
  const keys: GapBucketKey[] = [
    'left_end', 'left_tackle', 'left_guard', 'middle', 'right_guard', 'right_tackle', 'right_end',
    'left_unknown_gap', 'right_unknown_gap', 'not_recorded',
  ];
  const buckets = keys.map((k, i) => bucket(k, k === 'right_end' ? 0 : 10 + i * 5, (10 + i * 5) * 4, 0.5));
  buckets[0] = bucket('left_end', 5, 20, null);
  buckets[1] = bucket('left_tackle', 20, 90, 0.6);
  const league = keys.map((k) => bucket(k, 100, 400, 0.5));
  const t = (bs: GapBucket[]) => ({ carries: bs.reduce((s, b) => s + b.carries, 0), yards: bs.reduce((s, b) => s + b.yards, 0) });
  return {
    subject: { kind: 'team', key: 'KC' },
    season: 2025,
    season_type: 'REG',
    seasons: [2025],
    available: true,
    last_completed_season: 2025,
    season_in_progress: true,
    season_games_scored: 168,
    buckets,
    total: t(buckets),
    league,
    league_total: t(league),
    charting: null,
    attribution,
  };
}

describe('arrowWidth', () => {
  it('is proportional with a 2px floor', () => {
    expect(arrowWidth(50, 100)).toBe(6);
    expect(arrowWidth(25, 100)).toBe(3);
    expect(arrowWidth(10, 100)).toBe(2);
    expect(arrowWidth(0, 100)).toBe(2);
    expect(arrowWidth(5, 0)).toBe(2);
  });
});

describe('runGapView', () => {
  it('draws only the seven gap keys that have carries and lists unknown gaps as text', () => {
    const r = gaps();
    const v = runGapView(r);
    expect(v.kind).toBe('ready');
    expect(v.arrows.map((a) => a.key)).not.toContain('right_end');
    expect(v.arrows).toHaveLength(6);
    expect(v.undrawn.map((u) => u.key)).toEqual(['left_unknown_gap', 'right_unknown_gap']);
    expect(v.undrawn[0].text).toMatch(/^Left \(gap not recorded\): \d+ carries\.$/);
    expect(v.bucketCarries).toBe(r.total.carries);
    expect(v.bucketYards).toBe(r.total.yards);
  });
  it('fills by success vs league for the same key and white when null', () => {
    const v = runGapView(gaps());
    expect(v.arrows.find((a) => a.key === 'left_end')!.fill).toBe('white');
    expect(v.arrows.find((a) => a.key === 'left_tackle')!.fill).toBe('above-league');
    expect(v.arrows.find((a) => a.key === 'left_guard')!.fill).toBe('white');
    const r = gaps();
    r.buckets[2] = bucket('left_guard', 30, 100, 0.4);
    expect(runGapView(r).arrows.find((a) => a.key === 'left_guard')!.fill).toBe('below-league');
  });
  it('builds the arrow label with dashes for nulls and flags small carries', () => {
    const a = runGapView(gaps()).arrows.find((x) => x.key === 'left_end')!;
    expect(a.text).toBe('left_end · 5 car · 4.0 YPC · — success · — vs league');
    expect(a.small).toBe(true);
    const t = runGapView(gaps()).arrows.find((x) => x.key === 'left_tackle')!;
    expect(t.text).toContain('+10.0 pts vs league');
  });
  it('carries the season progress note', () => {
    expect(runGapView(gaps()).seasonNote).toBe('Season in progress: 168 games');
  });
});

describe('classifyDriveResult', () => {
  it('classifies case-insensitively', () => {
    const k = (s: string | null) => classifyDriveResult(s).kind;
    expect(k('Touchdown')).toBe('td');
    expect(k('Field goal')).toBe('fg');
    expect(k('FIELD GOAL')).toBe('fg');
    expect(k('Missed field goal')).toBe('other');
    expect(k('Punt')).toBe('punt');
    for (const s of ['Interception', 'Fumble', 'Turnover', 'Turnover on downs']) expect(k(s)).toBe('turnover');
    expect(k('End of half')).toBe('other');
    expect(k('Safety')).toBe('other');
    expect(k(null)).toBe('other');
    expect(k('weird')).toBe('other');
  });
  it('handles opponent touchdown, words and glyphs', () => {
    const o = classifyDriveResult('Opp touchdown');
    expect(o.kind).toBe('turnover');
    expect(o.detail).toBe('Turnover, returned for TD');
    expect(classifyDriveResult('weird').word).toBe('No score');
    const glyphs = ['Touchdown', 'Field goal', 'Punt', 'Fumble', 'weird'].map((s) => classifyDriveResult(s).glyph);
    expect(glyphs).toEqual(['TD', 'FG', 'P', 'TO', '·']);
  });
});

function drive(over: Partial<DriveItem>): DriveItem {
  return {
    drive_id: '1',
    team: 'KC',
    start_yardline_100: 75,
    end_yardline_100: 20,
    start_qtr: 1,
    start_clock: '12:30',
    result: 'Touchdown',
    plays_n: 8,
    yards: 55,
    is_score: true,
    plays: [],
    ...over,
  };
}

describe('driveRows', () => {
  const resp = (drives: DriveItem[]): DriveChartResponse => ({
    espn_game_id: '401',
    source: 'stored',
    live: false,
    live_verified: true,
    teams: { home: 'KC', away: 'BUF' },
    drives,
    totals: { drives: drives.length, plays: 0, unassigned_plays: 0, source_plays: 0 },
    source_note: null,
  });
  it('splits lanes, orders by drive and builds labels', () => {
    const v = driveRows(resp([drive({ team: 'BUF', start_clock: null }), drive({ team: 'KC' })]));
    expect(v.rows.map((r) => r.n)).toEqual([1, 2]);
    expect(v.away).toHaveLength(1);
    expect(v.home).toHaveLength(1);
    expect(v.rows[0].label).toBe('BUF · Q1');
    expect(v.rows[1].label).toBe('KC · Q1 · 12:30');
  });
  it('turns uncharted drives into text rows', () => {
    const v = driveRows(resp([drive({}), drive({ end_yardline_100: null })]));
    expect(v.rows[1].charted).toBe(false);
    expect(v.rows[1].text).toBe('Drive 2: start or end yard line not charted.');
    expect(v.rows[0].text).toBeNull();
  });
});

describe('season helpers', () => {
  it('routeSeasonPlan falls back to the last completed season', () => {
    expect(routeSeasonPlan({ available: false, season: 2026, last_completed_season: 2025 })).toEqual({
      refetchSeason: 2025,
      label: 'Last completed season (2025)',
    });
    expect(routeSeasonPlan({ available: true, season: 2025, last_completed_season: 2025 })).toEqual({
      refetchSeason: null,
      label: null,
    });
  });
  it('seasonProgressNote', () => {
    expect(seasonProgressNote({ season_in_progress: true, season_games_scored: 168 })).toBe('Season in progress: 168 games');
    expect(seasonProgressNote({ season_in_progress: false, season_games_scored: 168 })).toBeNull();
  });
});

describe('hashNote', () => {
  const base: ChartingSummary = {
    hash_l: 1, hash_m: 1, hash_r: 0, most_common_hash: 'M', hash_tied: true, box_avg: 6.84, box_n: 30,
  };
  it('tied shows the middle with the tie label', () => {
    const n = hashNote(base);
    expect(n).toMatchObject({ ballHash: 'M', charted: true, tied: true });
    expect(n.label).toBe('Ball spot: hashes evenly split (middle shown).');
    expect(n.boxText).toBe('Average defenders in box: 6.8 (30 plays charted).');
  });
  it('charted non-tied and uncharted', () => {
    expect(hashNote({ ...base, most_common_hash: 'L', hash_tied: false }).label).toBe(
      'Ball spot: most common charted hash (L).',
    );
    const none = hashNote(null);
    expect(none).toMatchObject({ ballHash: null, charted: false, tied: false, boxText: null });
    expect(none.label).toBe('Illustrative: hash/box not charted.');
    expect(none.ballLabel).toBe('Ball spot: not charted');
  });
});

describe('fieldViewRole', () => {
  it('maps position to role', () => {
    expect(fieldViewRole('QB')).toBe('passer');
    expect(fieldViewRole('WR')).toBe('receiver');
    expect(fieldViewRole('TE')).toBe('receiver');
    expect(fieldViewRole('RB')).toBe('rusher');
    expect(fieldViewRole('FB')).toBe('rusher');
    expect(fieldViewRole('K')).toBeNull();
    expect(fieldViewRole(null)).toBeNull();
  });
});
