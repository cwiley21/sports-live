// Synthetic fixture. Imported only by tests and the dev playground, never by production code.
import type {
  CoverageBucket,
  CoverageBucketKey,
  CoverageItem,
  CoverageRushResponse,
  CoverageTotals,
} from '../api/nflAnalytics';

export type CoverageFixtureState =
  | 'empty'
  | 'sparse'
  | 'dense'
  | 'fallback'
  | 'not_charted'
  | 'unavailable'
  | 'total';

const LABELS: Record<CoverageBucketKey, string> = {
  '3_or_fewer': '3 or fewer rushers',
  '4': '4 rushers',
  '5_plus': '5+ rushers',
  not_charted: 'No rusher count',
};
const KEYS: CoverageBucketKey[] = ['3_or_fewer', '4', '5_plus', 'not_charted'];

export function coverageBucket(
  key: CoverageBucketKey,
  dropbacks: number | null,
  attempts: number | null = dropbacks == null ? null : Math.round(dropbacks * 0.92),
  completions: number | null = attempts == null ? null : Math.round(attempts * 0.62),
  sacks: number | null = dropbacks == null ? null : Math.round(dropbacks * 0.06),
  interceptions: number | null = dropbacks == null ? null : Math.round(dropbacks * 0.02),
  epaPerDropback: number | null = dropbacks == null ? null : 0.02,
): CoverageBucket {
  return {
    key,
    label: LABELS[key],
    dropbacks,
    attempts,
    completions,
    sacks,
    interceptions,
    epa_sum: epaPerDropback != null && dropbacks != null ? epaPerDropback * dropbacks : null,
    epa_per_dropback: dropbacks ? epaPerDropback : dropbacks === 0 ? null : epaPerDropback,
  };
}

/** counts are dropbacks per bucket in [3_or_fewer, 4, 5_plus, not_charted] order. */
export function coverageItem(
  key: string,
  label: string,
  counts: [number, number, number, number],
  opts: { man_zone?: 'man' | 'zone' | null; league_scale?: number; epa?: number } = {},
): CoverageItem {
  const { man_zone = null, league_scale = 12, epa = 0.03 } = opts;
  const dropbacks = counts.reduce((s, n) => s + n, 0);
  const notCharted = counts[3];
  const mk = (cs: number[]) => KEYS.map((k, i) => coverageBucket(k, cs[i], undefined, undefined, undefined, undefined, epa));
  return {
    key,
    label,
    not_charted: notCharted,
    charted_dropbacks: dropbacks - notCharted,
    man_zone,
    man_dropbacks: man_zone === 'man' ? dropbacks : 0,
    zone_dropbacks: man_zone === 'zone' ? dropbacks : 0,
    dropbacks,
    usage_share: null,
    buckets: mk(counts),
    league_buckets: mk(counts.map((n) => n * league_scale + 7)),
  };
}

const sumKey = (items: CoverageItem[], f: (b: CoverageBucket) => number | null) =>
  items.reduce((s, c) => s + c.buckets.reduce((t, b) => t + (f(b) ?? 0), 0), 0);

function totalsOf(items: CoverageItem[], unlabelled: number): CoverageTotals {
  return {
    dropbacks: items.reduce((s, c) => s + c.dropbacks, 0) + unlabelled,
    attempts: sumKey(items, (b) => b.attempts),
    completions: sumKey(items, (b) => b.completions),
    sacks: sumKey(items, (b) => b.sacks),
    interceptions: sumKey(items, (b) => b.interceptions),
    epa_sum: sumKey(items, (b) => b.epa_sum),
  };
}

function withShares(items: CoverageItem[]): CoverageItem[] {
  const all = items.reduce((s, c) => s + c.dropbacks, 0);
  return items.map((c) => ({ ...c, usage_share: all > 0 ? c.dropbacks / all : null }));
}

const DENSE: CoverageItem[] = [
  coverageItem('cover-3', 'Cover 3', [30, 150, 40, 10], { man_zone: 'zone' }),
  coverageItem('cover-1', 'Cover 1', [20, 140, 35, 5], { man_zone: 'man' }),
  coverageItem('cover-2', 'Cover 2', [15, 80, 20, 5], { man_zone: 'zone' }),
  coverageItem('cover-4', 'Cover 4', [12, 70, 18, 0], { man_zone: 'zone' }),
  coverageItem('2-man', '2-Man', [6, 30, 14, 0], { man_zone: 'man' }),
  coverageItem('combo', 'Combo', [8, 34, 12, 6], { man_zone: null }),
  coverageItem('prevent', 'Prevent', [3, 12, 5, 0], { man_zone: 'zone' }),
];

const SPARSE: CoverageItem[] = [
  coverageItem('cover-3', 'Cover 3', [2, 11, 0, 1], { man_zone: 'zone' }),
  coverageItem('cover-1', 'Cover 1', [0, 9, 3, 0], { man_zone: 'man' }),
];

function make(
  items: CoverageItem[],
  over: Partial<CoverageRushResponse> = {},
  unlabelled = 0,
  kind: 'defense' | 'offense' | 'qb' = 'defense',
): CoverageRushResponse {
  const shared = withShares(items);
  const total = totalsOf(shared, unlabelled);
  const league: CoverageTotals = {
    dropbacks: total.dropbacks * 30,
    attempts: total.attempts * 30,
    completions: total.completions * 30,
    sacks: total.sacks * 30 || 10,
    interceptions: total.interceptions * 30 || 4,
    epa_sum: total.epa_sum * 30,
  };
  return {
    subject: { kind, key: kind === 'qb' ? '4000' : '12' },
    season: 2025,
    requested_season: null,
    fell_back: false,
    scope: 'season',
    season_range: null,
    season_type: 'REG',
    seasons: [2025, 2024, 2018, 2017],
    coverage_seasons: [2025, 2024, 2018],
    last_coverage_season: 2025,
    last_completed_season: 2025,
    labels_charted: true,
    available: true,
    coverages: shared,
    unlabelled_dropbacks: unlabelled,
    total,
    league_total: league,
    source_note: null,
    charting: null,
    attribution: { nflverse: true, ngs: false, ftn: true, source_as_of: '2026-01-15' },
    ...over,
  };
}

export function coverageFixtureFor(
  state: CoverageFixtureState,
  opts: { kind?: 'defense' | 'offense' | 'qb' } = {},
): CoverageRushResponse {
  const kind = opts.kind ?? 'defense';
  switch (state) {
    case 'empty':
      return make([], {}, 0, kind);
    case 'sparse':
      return make(SPARSE, {}, 4, kind);
    case 'dense':
      return make(DENSE, {}, 22, kind);
    case 'fallback':
      return make(DENSE, { requested_season: 2026, season: 2025, fell_back: true }, 22, kind);
    case 'not_charted':
      return make([], { season: 2017, labels_charted: false, available: false, coverage_seasons: [2018, 2024, 2025] }, 0, kind);
    case 'unavailable':
      return make([], { season: 2021, available: false }, 0, kind);
    case 'total':
      return make(
        DENSE,
        {
          scope: 'total',
          season_range: { from: 2018, to: 2025 },
          source_note: 'Combined across charted seasons 2018 to 2025.',
        },
        22,
        kind,
      );
  }
}

const ALL_SHELLS: Array<[string, string, 'man' | 'zone']> = [
  ['cover-0', 'Cover 0', 'man'],
  ['cover-1', 'Cover 1', 'man'],
  ['cover-2', 'Cover 2', 'zone'],
  ['2-man', '2-Man', 'man'],
  ['cover-3', 'Cover 3', 'zone'],
  ['cover-4', 'Cover 4', 'zone'],
  ['cover-6', 'Cover 6', 'zone'],
  ['cover-9', 'Cover 9', 'zone'],
];

/** One entry per coverage shell, for the dev playground review section. */
export function coverageFixtureAllShells(state: 'empty' | 'sparse' | 'dense'): CoverageRushResponse {
  if (state === 'empty') {
    return make(
      ALL_SHELLS.map(([k, l, mz]) => coverageItem(k, l, [0, 0, 0, 0], { man_zone: mz })),
      {},
      0,
    );
  }
  const counts: [number, number, number, number] = state === 'sparse' ? [1, 8, 4, 0] : [30, 150, 40, 10];
  return make(
    ALL_SHELLS.map(([k, l, mz]) => coverageItem(k, l, counts, { man_zone: mz })),
    {},
    state === 'sparse' ? 3 : 22,
  );
}
