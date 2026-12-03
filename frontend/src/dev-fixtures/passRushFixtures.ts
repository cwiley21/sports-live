// Synthetic fixture. Imported only by tests and the dev playground, never by production code.
import type { PassRushBucket, PassRushBucketKey, PassRushResponse } from '../api/nflAnalytics';

const LABELS: Record<PassRushBucketKey, string> = {
  '3_or_fewer': '3 or fewer rushers',
  '4': '4 rushers',
  '5_plus': '5+ rushers',
  not_charted: 'No rusher count',
};

export function bucket(
  key: PassRushBucketKey,
  dropbacks: number | null,
  attempts: number | null,
  completions: number | null,
  epaPerDropback: number | null = null,
): PassRushBucket {
  return {
    key,
    label: LABELS[key],
    dropbacks,
    attempts,
    completions,
    epa_sum: epaPerDropback != null && dropbacks != null ? epaPerDropback * dropbacks : null,
    epa_per_dropback: epaPerDropback,
    pressure_dropbacks: null,
    pressure_n: null,
  };
}

const totals = (bs: PassRushBucket[]) => ({
  dropbacks: bs.reduce((s, b) => s + (b.dropbacks ?? 0), 0),
  attempts: bs.reduce((s, b) => s + (b.attempts ?? 0), 0),
  completions: bs.reduce((s, b) => s + (b.completions ?? 0), 0),
  epa_sum: bs.reduce((s, b) => s + (b.epa_sum ?? 0), 0),
});

const LEAGUE: PassRushBucket[] = [
  bucket('3_or_fewer', 900, 800, 520),
  bucket('4', 10000, 10000, 6100, 0.05),
  bucket('5_plus', 5000, 5000, 2800, -0.02),
  bucket('not_charted', 100, 90, 55),
];

function make(over: Partial<PassRushResponse> & { buckets: PassRushBucket[] }): PassRushResponse {
  return {
    subject: { kind: 'team', key: 'KC' },
    season: 2025,
    season_type: 'REG',
    seasons: [2025, 2024, 2023, 2022, 2021],
    available: true,
    last_completed_season: 2025,
    total: totals(over.buckets),
    league: LEAGUE,
    league_total: totals(LEAGUE),
    source_note: null,
    attribution: { nflverse: true, ngs: false, ftn: true, source_as_of: '2026-01-01' },
    ...over,
  };
}

export const fixtureReady: PassRushResponse = make({
  charting: { hash_l: 40, hash_m: 60, hash_r: 112, most_common_hash: 'R', hash_tied: false, box_avg: 6.4, box_n: 212 },
  buckets: [
    bucket('3_or_fewer', 23, 20, 12),
    bucket('4', 210, 125, 81, 0.04),
    bucket('5_plus', 92, 92, 38, -0.1),
    bucket('not_charted', 5, 4, 2),
  ],
});

export const fixtureSmallSample: PassRushResponse = make({
  charting: null,
  buckets: [
    bucket('3_or_fewer', 0, 0, 0),
    bucket('4', 29, 25, 16),
    bucket('5_plus', 92, 92, 38),
    bucket('not_charted', 0, 0, 0),
  ],
});

export const fixtureSparse: PassRushResponse = make({
  buckets: [
    bucket('3_or_fewer', 0, 0, 0),
    bucket('4', 12, 10, 6),
    bucket('5_plus', 7, 7, 3),
    bucket('not_charted', 0, 0, 0),
  ],
});

export const fixtureDense: PassRushResponse = make({
  buckets: [
    bucket('3_or_fewer', 150, 130, 85),
    bucket('4', 1400, 1000, 650, 0.03),
    bucket('5_plus', 700, 600, 330, -0.05),
    bucket('not_charted', 20, 18, 10),
  ],
});

export const fixturePreFtn: PassRushResponse = make({
  season: 2021,
  buckets: [
    bucket('3_or_fewer', null, null, null),
    bucket('4', null, null, null),
    bucket('5_plus', null, null, null),
    bucket('not_charted', 600, 520, 340),
  ],
});

export const fixtureEmpty: PassRushResponse = make({
  buckets: [
    bucket('3_or_fewer', 0, 0, 0),
    bucket('4', 0, 0, 0),
    bucket('5_plus', 0, 0, 0),
    bucket('not_charted', 0, 0, 0),
  ],
});

export const fixtureUnavailable: PassRushResponse = make({
  season: 2027,
  available: false,
  last_completed_season: 2025,
  buckets: [],
});

export const fixtureUnavailablePast: PassRushResponse = make({
  season: 2024,
  available: false,
  last_completed_season: 2025,
  buckets: [],
});

export const fixtureQb: PassRushResponse = make({
  subject: { kind: 'qb', key: '3139477' },
  buckets: [
    bucket('3_or_fewer', 30, 26, 18),
    bucket('4', 400, 300, 200, 0.08),
    bucket('5_plus', 180, 160, 95, -0.03),
    bucket('not_charted', 10, 8, 5),
  ],
});

export function passRushFixtureFor(kind: 'empty' | 'sparse' | 'dense'): PassRushResponse {
  if (kind === 'empty') return fixtureEmpty;
  if (kind === 'sparse') return fixtureSparse;
  return fixtureDense;
}
