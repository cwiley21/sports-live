// Synthetic fixture (dev only). Imported only by tests and the dev playground, never by production code.
import type {
  ChartingSummary,
  DriveChartResponse,
  DriveItem,
  GapBucket,
  GapBucketKey,
  RoutesResponse,
  RunGapsResponse,
  ThrowCell,
  ThrowZonesResponse,
} from '../api/nflAnalytics';

export type FixtureState = 'empty' | 'sparse' | 'dense';

const attribution = { nflverse: true, ngs: false, ftn: true, source_as_of: '2026-01-01' };
const LANES = ['left', 'middle', 'right'] as const;
const DEPTHS = ['behind_los', 'short', 'intermediate', 'deep'] as const;
const LANE_LABEL = { left: 'Left', middle: 'Middle', right: 'Right', not_recorded: 'Not recorded' } as const;
const DEPTH_LABEL = {
  behind_los: 'Behind LOS (under 0 air yds)',
  short: 'Short (0 to 9)',
  intermediate: 'Intermediate (10 to 19)',
  deep: 'Deep (20+)',
  not_recorded: 'Not recorded',
} as const;

// ---------------------------------------------------------------- throw zones

function throwCell(
  lane: ThrowCell['lane'],
  depth: ThrowCell['depth'],
  attempts: number,
  completions: number,
  epaPerAttempt = 0.1,
): ThrowCell {
  return {
    lane,
    depth,
    lane_label: LANE_LABEL[lane],
    depth_label: DEPTH_LABEL[depth],
    attempts,
    completions,
    completion_pct: attempts > 0 ? completions / attempts : null,
    epa_sum: attempts > 0 ? epaPerAttempt * attempts : 0,
    epa_per_attempt: attempts > 0 ? epaPerAttempt : null,
  };
}

const throwTotals = (cs: ThrowCell[]) => ({
  attempts: cs.reduce((s, c) => s + c.attempts, 0),
  completions: cs.reduce((s, c) => s + c.completions, 0),
  epa_sum: cs.reduce((s, c) => s + c.epa_sum, 0),
});

function leagueThrowCells(): ThrowCell[] {
  const out: ThrowCell[] = [];
  for (const l of LANES) for (const d of DEPTHS) {
    out.push(throwCell(l, d, 2000, d === 'deep' ? 800 : d === 'behind_los' ? 1500 : 1300, 0.05));
  }
  out.push(throwCell('not_recorded', 'not_recorded', 120, 60, 0));
  return out;
}

export function throwZoneFixtureFor(state: FixtureState): ThrowZonesResponse {
  const league = leagueThrowCells();
  let cells: ThrowCell[] = [];
  if (state === 'dense') {
    for (const l of LANES) for (const d of DEPTHS) {
      const att = 40 + (l === 'middle' ? 15 : 0);
      cells.push(throwCell(l, d, att, Math.round(att * (d === 'deep' ? 0.42 : 0.68)), d === 'deep' ? 0.2 : 0.08));
    }
    cells.push(throwCell('not_recorded', 'not_recorded', 6, 3, 0));
  } else if (state === 'sparse') {
    for (const l of LANES) for (const d of DEPTHS) {
      const small = (l === 'right' && d === 'deep') || (l === 'left' && d === 'behind_los');
      cells.push(throwCell(l, d, small ? 4 : 18, small ? 2 : 11, 0.04));
    }
    cells.push(throwCell('not_recorded', 'not_recorded', 2, 1, 0));
    // A null league value: the league cell for left / short has no attempts.
    const i = league.findIndex((c) => c.lane === 'left' && c.depth === 'short');
    league[i] = throwCell('left', 'short', 0, 0, 0);
  } else {
    cells = [];
  }
  const total = state === 'empty' ? { attempts: 0, completions: 0, epa_sum: 0 } : throwTotals(cells);
  return {
    subject: { kind: 'team', key: 'KC' },
    season: 2025,
    season_type: 'REG',
    seasons: [2025, 2024, 2023, 2022, 2021],
    available: true,
    last_completed_season: 2025,
    season_in_progress: state === 'sparse',
    season_games_scored: state === 'sparse' ? 3 : null,
    cells,
    total,
    league,
    league_total: throwTotals(league),
    source_note: null,
    attribution,
  };
}

// ------------------------------------------------------------------ run gaps

const GAP_LABELS: Record<GapBucketKey, string> = {
  left_end: 'Left end',
  left_tackle: 'Left tackle',
  left_guard: 'Left guard',
  middle: 'Middle (no gap)',
  right_guard: 'Right guard',
  right_tackle: 'Right tackle',
  right_end: 'Right end',
  left_unknown_gap: 'Left (gap not recorded)',
  right_unknown_gap: 'Right (gap not recorded)',
  not_recorded: 'Not recorded',
};
const GAP_KEYS = Object.keys(GAP_LABELS) as GapBucketKey[];

function gapBucket(key: GapBucketKey, carries: number, yards: number, success: number | null): GapBucket {
  return {
    key,
    label: GAP_LABELS[key],
    location: null,
    gap: null,
    carries,
    yards,
    ypc: carries > 0 ? yards / carries : null,
    success_n: carries,
    success_pct: carries > 0 ? success : null,
  };
}

const gapTotals = (bs: GapBucket[]) => ({
  carries: bs.reduce((s, b) => s + b.carries, 0),
  yards: bs.reduce((s, b) => s + b.yards, 0),
});

const CHARTED_L: ChartingSummary = {
  hash_l: 60,
  hash_m: 12,
  hash_r: 8,
  most_common_hash: 'L',
  hash_tied: false,
  box_avg: 6.9,
  box_n: 70,
};
const UNCHARTED: ChartingSummary = {
  hash_l: null,
  hash_m: null,
  hash_r: null,
  most_common_hash: null,
  hash_tied: false,
  box_avg: null,
  box_n: 0,
};

/** `charted` true gives hash L and a box average; false gives null hash and box_n 0. */
export function runGapFixtureFor(state: FixtureState, charted = true): RunGapsResponse {
  const league = GAP_KEYS.map((k) => gapBucket(k, 1000, 4300, 0.45));
  let buckets: GapBucket[];
  if (state === 'dense') {
    buckets = [
      gapBucket('left_end', 40, 180, 0.5),
      gapBucket('left_tackle', 60, 290, 0.52),
      gapBucket('left_guard', 80, 340, 0.42),
      gapBucket('middle', 120, 520, 0.47),
      gapBucket('right_guard', 70, 260, 0.38),
      gapBucket('right_tackle', 55, 250, 0.45),
      gapBucket('right_end', 35, 120, 0.4),
      gapBucket('left_unknown_gap', 12, 40, 0.4),
      gapBucket('right_unknown_gap', 9, 31, 0.4),
      gapBucket('not_recorded', 6, 20, 0.4),
    ];
  } else if (state === 'sparse') {
    buckets = [
      gapBucket('left_end', 4, 10, null),
      gapBucket('left_tackle', 15, 60, 0.5),
      gapBucket('left_guard', 9, 30, 0.33),
      gapBucket('middle', 22, 95, 0.45),
      gapBucket('right_guard', 0, 0, null),
      gapBucket('right_tackle', 12, 51, 0.5),
      gapBucket('right_end', 3, 5, null),
      gapBucket('left_unknown_gap', 2, 7, 0.5),
      gapBucket('right_unknown_gap', 0, 0, null),
      gapBucket('not_recorded', 1, 2, 0.5),
    ];
  } else {
    buckets = GAP_KEYS.map((k) => gapBucket(k, 0, 0, null));
  }
  return {
    subject: { kind: 'team', key: 'KC' },
    season: 2025,
    season_type: 'REG',
    seasons: [2025, 2024, 2023, 2022, 2021],
    available: true,
    last_completed_season: 2025,
    season_in_progress: state === 'sparse',
    season_games_scored: state === 'sparse' ? 3 : null,
    buckets,
    total: gapTotals(buckets),
    league,
    league_total: gapTotals(league),
    charting: charted ? CHARTED_L : UNCHARTED,
    attribution,
  };
}

// -------------------------------------------------------------------- drives

function drive(n: number, over: Partial<DriveItem> = {}): DriveItem {
  return {
    drive_id: String(n),
    team: n % 2 ? 'KC' : 'BUF',
    start_yardline_100: 75,
    end_yardline_100: 30,
    start_qtr: 1 + Math.floor((n - 1) / 3),
    start_clock: '10:00',
    result: 'Punt',
    plays_n: 6,
    yards: 45,
    is_score: false,
    plays: [],
    ...over,
  };
}

const driveResponse = (drives: DriveItem[], over: Partial<DriveChartResponse> = {}): DriveChartResponse => ({
  espn_game_id: '401000001',
  source: 'stored',
  live: false,
  live_verified: true,
  teams: { home: 'KC', away: 'BUF' },
  drives,
  totals: {
    drives: drives.length,
    plays: drives.reduce((s, d) => s + d.plays_n, 0),
    unassigned_plays: 0,
    source_plays: drives.reduce((s, d) => s + d.plays_n, 0),
  },
  source_note: null,
  ...over,
});

export function driveFixtureFor(state: FixtureState): DriveChartResponse {
  if (state === 'empty') return driveResponse([]);
  if (state === 'sparse') {
    return driveResponse([
      drive(1, { result: 'Touchdown', is_score: true, end_yardline_100: 0 }),
      drive(2, { start_yardline_100: null, result: 'Punt' }),
      drive(3, { result: 'Missed field goal', start_clock: null }),
    ]);
  }
  return driveResponse([
    drive(1, { result: 'Touchdown', is_score: true, end_yardline_100: 0, yards: 75 }),
    drive(2, { result: 'Field goal', is_score: true, end_yardline_100: 12 }),
    drive(3, { result: 'Punt' }),
    drive(4, { result: 'Interception', end_yardline_100: 45 }),
    drive(5, { result: 'Opp touchdown', end_yardline_100: 60 }),
    drive(6, { result: 'Turnover on downs', end_yardline_100: 40 }),
    drive(7, { result: 'End of half', end_yardline_100: 50 }),
    drive(8, { result: 'Fumble', end_yardline_100: 55 }),
  ]);
}

/** A game in progress: live true, not yet verified against a live game. */
export function liveDriveFixture(): DriveChartResponse {
  return driveResponse(
    [drive(1, { result: 'Touchdown', is_score: true, end_yardline_100: 0 }), drive(2, { result: null, end_yardline_100: 48 })],
    { live: true, live_verified: false, source: 'espn' },
  );
}

// -------------------------------------------------------------------- routes

export function routeFixtureFor(state: FixtureState): RoutesResponse {
  const rows =
    state === 'dense'
      ? [
          { route: 'Slant', targets: 40, catches: 29, epa_sum: 8, epa_per_target: 0.2 },
          { route: 'Go', targets: 30, catches: 11, epa_sum: 6, epa_per_target: 0.2 },
          { route: 'Out', targets: 25, catches: 17, epa_sum: 2.5, epa_per_target: 0.1 },
          { route: 'Curl', targets: 22, catches: 16, epa_sum: 1.1, epa_per_target: 0.05 },
        ]
      : state === 'sparse'
        ? [
            { route: 'Slant', targets: 12, catches: 8, epa_sum: 2.4, epa_per_target: 0.2 },
            { route: 'Corner', targets: 4, catches: 1, epa_sum: -0.8, epa_per_target: -0.2 },
            { route: 'Wheel', targets: 0, catches: 0, epa_sum: 0, epa_per_target: null },
          ]
        : [];
  const total = rows.length
    ? {
        targets: rows.reduce((s, r) => s + r.targets, 0),
        catches: rows.reduce((s, r) => s + r.catches, 0),
        epa_sum: rows.reduce((s, r) => s + r.epa_sum, 0),
      }
    : { targets: 0, catches: 0, epa_sum: 0 };
  return {
    subject: { kind: 'receiver', key: '4361411' },
    season: 2025,
    season_type: 'REG',
    seasons: [2025, 2024, 2023],
    available: true,
    last_completed_season: 2025,
    routes: rows,
    total,
    source_note: null,
    attribution,
  };
}
