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
} from '../../../api/nflAnalytics';

/** Pure view model for the NFL field views. No React, no fetching. Null stays null and shows an em dash. */

export const SMALL_SAMPLE_MIN = 10;
export const DASH = '—';
export const SMALL_SAMPLE_FOOTNOTE =
  'Fewer than 10 attempts. This is a stability flag, not a significance test.';
export const MIN_ARROW_PX = 2;
export const MAX_ARROW_PX = 12;

// ---------------------------------------------------------------- numbers

/** Percentage points between two fractions (subject minus reference). Null if either is missing. */
export function diffPts(subject: number | null | undefined, reference: number | null | undefined): number | null {
  if (subject == null || reference == null) return null;
  if (!Number.isFinite(subject) || !Number.isFinite(reference)) return null;
  return (subject - reference) * 100;
}

/** Percentage points to signed text with one decimal and an ASCII hyphen-minus. Null gives null. */
export function formatPts(points: number | null | undefined): string | null {
  if (points == null || !Number.isFinite(points)) return null;
  const fixed = Math.abs(points).toFixed(1);
  if (Number(fixed) === 0) return '0.0 pts';
  return `${points < 0 ? '-' : '+'}${fixed} pts`;
}

/** Stability flag, not significance. Null counts are small (they show a dash, never 0). */
export function isSmallSample(n: number | null | undefined): boolean {
  return n == null || n < SMALL_SAMPLE_MIN;
}

export type DiffTone = 'above' | 'neutral' | 'below';

/** Discrete color domain: decided on the rounded one-decimal value so 0.0 is neutral. */
function toneOf(points: number | null): DiffTone | null {
  if (points == null) return null;
  const r = Number(points.toFixed(1));
  if (r === 0) return 'neutral';
  return r > 0 ? 'above' : 'below';
}

const rate = (num: number | null | undefined, den: number | null | undefined): number | null =>
  num == null || den == null || den <= 0 ? null : num / den;

export function formatRate(fraction: number | null | undefined): string {
  if (fraction == null || !Number.isFinite(fraction)) return DASH;
  return `${(fraction * 100).toFixed(1)}%`;
}

function formatEpa(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return DASH;
  const fixed = Math.abs(v).toFixed(2);
  if (Number(fixed) === 0) return '0.00';
  return `${v < 0 ? '-' : '+'}${fixed}`;
}

const fixed1 = (v: number | null | undefined): string =>
  v == null || !Number.isFinite(v) ? DASH : v.toFixed(1);

// ------------------------------------------------------------- throw zones

export type ViewKind = 'ready' | 'empty' | 'unavailable';
export type LaneId = 'left' | 'middle' | 'right';
export type BandId = 'behind_los' | 'short' | 'intermediate' | 'deep';

export const LANE_ORDER: readonly LaneId[] = ['left', 'middle', 'right'];
export const BAND_ORDER: readonly BandId[] = ['behind_los', 'short', 'intermediate', 'deep'];

export interface ZoneCellView {
  lane: LaneId;
  band: BandId;
  laneLabel: string;
  depthLabel: string;
  attempts: number;
  completions: number;
  completionPct: number | null;
  compText: string;
  attText: string;
  epaText: string;
  diff: number | null;
  diffText: string;
  tone: DiffTone | null;
  small: boolean;
  /** Behind LOS cells draw only two lines (completion % and attempts). */
  showExtras: boolean;
}

export interface ThrowZoneView {
  kind: ViewKind;
  grid: ZoneCellView[];
  leagueGrid: ZoneCellView[];
  notRecorded: number;
  notRecordedText: string | null;
  headlineCompletion: number | null;
  headlineText: string;
  attempts: number;
  smallCount: number;
  footnote: string | null;
  seasonNote: string | null;
}

const isRecorded = (c: ThrowCell) => c.lane !== 'not_recorded' && c.depth !== 'not_recorded';

function buildCell(
  lane: LaneId,
  band: BandId,
  cell: ThrowCell | undefined,
  referenceRate: number | null,
): ZoneCellView {
  const attempts = cell?.attempts ?? 0;
  const completions = cell?.completions ?? 0;
  const completionPct = cell ? (cell.completion_pct ?? rate(completions, attempts)) : null;
  const diff = diffPts(completionPct, referenceRate);
  const small = isSmallSample(cell ? attempts : null);
  return {
    lane,
    band,
    laneLabel: cell?.lane_label ?? lane,
    depthLabel: cell?.depth_label ?? band,
    attempts,
    completions,
    completionPct,
    compText: formatRate(completionPct),
    attText: cell ? `${attempts} att` : DASH,
    epaText: cell ? `EPA ${formatEpa(cell.epa_per_attempt)}` : `EPA ${DASH}`,
    diff,
    diffText: `${formatPts(diff) ?? DASH} vs league`,
    tone: toneOf(diff),
    small,
    showExtras: band !== 'behind_los',
  };
}

const find = (cells: ThrowCell[], lane: LaneId, band: BandId) =>
  cells.find((c) => c.lane === lane && c.depth === band);

export function throwZoneView(resp: ThrowZonesResponse): ThrowZoneView {
  const empty = (kind: ViewKind): ThrowZoneView => ({
    kind,
    grid: [],
    leagueGrid: [],
    notRecorded: 0,
    notRecordedText: null,
    headlineCompletion: null,
    headlineText: DASH,
    attempts: 0,
    smallCount: 0,
    footnote: null,
    seasonNote: seasonProgressNote(resp),
  });
  if (!resp.available) return empty('unavailable');
  if (!resp.total || resp.total.attempts <= 0) return empty('empty');

  const leagueOverall = rate(resp.league_total?.completions, resp.league_total?.attempts);
  const grid: ZoneCellView[] = [];
  const leagueGrid: ZoneCellView[] = [];
  for (const lane of LANE_ORDER) {
    for (const band of BAND_ORDER) {
      const leagueCell = find(resp.league ?? [], lane, band);
      const leagueRate = leagueCell ? (leagueCell.completion_pct ?? rate(leagueCell.completions, leagueCell.attempts)) : null;
      grid.push(buildCell(lane, band, find(resp.cells, lane, band), leagueRate));
      leagueGrid.push(buildCell(lane, band, leagueCell, leagueOverall));
    }
  }
  const notRecorded = resp.cells.filter((c) => !isRecorded(c)).reduce((s, c) => s + c.attempts, 0);
  const smallCount = grid.filter((c) => c.small).length;
  const headline = rate(resp.total.completions, resp.total.attempts);
  return {
    kind: 'ready',
    grid,
    leagueGrid,
    notRecorded,
    notRecordedText:
      notRecorded > 0 ? `Not recorded: ${notRecorded} attempts with no lane or air yards charted.` : null,
    headlineCompletion: headline,
    headlineText: formatRate(headline),
    attempts: resp.total.attempts,
    smallCount,
    footnote: smallCount > 0 ? SMALL_SAMPLE_FOOTNOTE : null,
    seasonNote: seasonProgressNote(resp),
  };
}

// ---------------------------------------------------------------- run gaps

/** Arrow width in px: proportional to carry share (12 x share), 2px floor so small gaps stay visible. */
export function arrowWidth(carries: number | null | undefined, total: number | null | undefined): number {
  if (carries == null || total == null || carries <= 0 || total <= 0) return MIN_ARROW_PX;
  return Math.max(MIN_ARROW_PX, MAX_ARROW_PX * (carries / total));
}

export const DRAWABLE_GAPS: readonly GapBucketKey[] = [
  'left_end',
  'left_tackle',
  'left_guard',
  'middle',
  'right_guard',
  'right_tackle',
  'right_end',
];

export type ArrowFill = 'above-league' | 'below-league' | 'white';

export interface GapArrowView {
  key: GapBucketKey;
  label: string;
  carries: number;
  width: number;
  fill: ArrowFill;
  diff: number | null;
  text: string;
  small: boolean;
}

export interface UndrawnGapRow {
  key: GapBucketKey;
  carries: number;
  text: string;
}

export interface RunGapView {
  kind: ViewKind;
  arrows: GapArrowView[];
  undrawn: UndrawnGapRow[];
  notRecordedCarries: number;
  bucketCarries: number;
  bucketYards: number;
  headlineYpc: string;
  carries: number;
  smallCount: number;
  footnote: string | null;
  seasonNote: string | null;
}

export function runGapView(resp: RunGapsResponse): RunGapView {
  const base = {
    arrows: [] as GapArrowView[],
    undrawn: [] as UndrawnGapRow[],
    notRecordedCarries: 0,
    bucketCarries: 0,
    bucketYards: 0,
    headlineYpc: DASH,
    carries: 0,
    smallCount: 0,
    footnote: null as string | null,
    seasonNote: seasonProgressNote(resp),
  };
  if (!resp.available) return { kind: 'unavailable', ...base };
  if (!resp.total || resp.total.carries <= 0) return { kind: 'empty', ...base };

  const league = new Map<string, GapBucket>((resp.league ?? []).map((b) => [b.key, b]));
  const arrows: GapArrowView[] = [];
  for (const key of DRAWABLE_GAPS) {
    const b = resp.buckets.find((x) => x.key === key);
    if (!b || b.carries <= 0) continue;
    const diff = diffPts(b.success_pct, league.get(key)?.success_pct);
    const tone = toneOf(diff);
    const fill: ArrowFill = tone === 'above' ? 'above-league' : tone === 'below' ? 'below-league' : 'white';
    const success = b.success_pct == null ? DASH : `${(b.success_pct * 100).toFixed(1)}%`;
    arrows.push({
      key,
      label: b.label,
      carries: b.carries,
      width: arrowWidth(b.carries, resp.total.carries),
      fill,
      diff,
      text: `${b.label} · ${b.carries} car · ${fixed1(b.ypc)} YPC · ${success} success · ${formatPts(diff) ?? DASH} vs league`,
      small: isSmallSample(b.carries),
    });
  }
  const undrawn: UndrawnGapRow[] = [];
  for (const [key, side] of [
    ['left_unknown_gap', 'Left'],
    ['right_unknown_gap', 'Right'],
  ] as const) {
    const b = resp.buckets.find((x) => x.key === key);
    if (b && b.carries > 0) {
      undrawn.push({ key, carries: b.carries, text: `${side} (gap not recorded): ${b.carries} carries.` });
    }
  }
  const nr = resp.buckets.find((x) => x.key === 'not_recorded');
  return {
    kind: 'ready',
    arrows,
    undrawn,
    notRecordedCarries: nr?.carries ?? 0,
    bucketCarries: resp.buckets.reduce((s, b) => s + b.carries, 0),
    bucketYards: resp.buckets.reduce((s, b) => s + b.yards, 0),
    headlineYpc: fixed1(rate(resp.total.yards, resp.total.carries)),
    carries: resp.total.carries,
    smallCount: arrows.filter((a) => a.small).length,
    footnote: arrows.some((a) => a.small) ? SMALL_SAMPLE_FOOTNOTE.replace('attempts', 'carries') : null,
    seasonNote: seasonProgressNote(resp),
  };
}

// ------------------------------------------------------------------ drives

export type DriveKind = 'td' | 'fg' | 'punt' | 'turnover' | 'other';

export interface DriveResultView {
  kind: DriveKind;
  word: string;
  glyph: string;
  detail: string | null;
}

export function classifyDriveResult(result: string | null | undefined): DriveResultView {
  const r = (result ?? '').trim().toLowerCase();
  const other: DriveResultView = { kind: 'other', word: 'No score', glyph: '·', detail: null };
  if (!r) return other;
  if (r.includes('opp') && r.includes('touchdown')) {
    return { kind: 'turnover', word: 'Turnover', glyph: 'TO', detail: 'Turnover, returned for TD' };
  }
  if (r.includes('missed')) return other;
  if (r.includes('touchdown')) return { kind: 'td', word: 'Touchdown', glyph: 'TD', detail: null };
  if (r.includes('field goal')) return { kind: 'fg', word: 'Field goal', glyph: 'FG', detail: null };
  if (r.includes('punt')) return { kind: 'punt', word: 'Punt', glyph: 'P', detail: null };
  if (r.includes('interception') || r.includes('fumble') || r.includes('turnover')) {
    return { kind: 'turnover', word: 'Turnover', glyph: 'TO', detail: null };
  }
  return other;
}

export interface DriveRowView {
  n: number;
  lane: 'away' | 'home' | null;
  charted: boolean;
  label: string;
  /** Text row for drives with no start or end yard line. */
  text: string | null;
  startYd: number | null;
  endYd: number | null;
  result: DriveResultView;
  drive: DriveItem;
}

export interface DriveRowsView {
  rows: DriveRowView[];
  away: DriveRowView[];
  home: DriveRowView[];
}

export function driveRows(resp: DriveChartResponse): DriveRowsView {
  const rows: DriveRowView[] = resp.drives.map((d, i) => {
    const n = i + 1;
    const charted = d.start_yardline_100 != null && d.end_yardline_100 != null;
    const lane =
      d.team != null && d.team === resp.teams.away ? 'away' : d.team != null && d.team === resp.teams.home ? 'home' : null;
    const head = [d.team, d.start_qtr != null ? `Q${d.start_qtr}` : null, d.start_clock].filter(
      (x): x is string => x != null && x !== '',
    );
    return {
      n,
      lane,
      charted,
      label: head.join(' · '),
      text: charted ? null : `Drive ${n}: start or end yard line not charted.`,
      startYd: d.start_yardline_100,
      endYd: d.end_yardline_100,
      result: classifyDriveResult(d.result),
      drive: d,
    };
  });
  return { rows, away: rows.filter((r) => r.lane === 'away'), home: rows.filter((r) => r.lane === 'home') };
}

// ------------------------------------------------------------- season, hash

export function routeSeasonPlan(
  resp: Pick<RoutesResponse, 'available' | 'season' | 'last_completed_season'>,
): { refetchSeason: number | null; label: string | null } {
  if (resp.available) return { refetchSeason: null, label: null };
  const last = resp.last_completed_season;
  if (last == null || last === resp.season) return { refetchSeason: null, label: null };
  return { refetchSeason: last, label: `Last completed season (${last})` };
}

export function seasonProgressNote(resp: {
  season_in_progress?: boolean;
  season_games_scored?: number | null;
}): string | null {
  if (!resp.season_in_progress || resp.season_games_scored == null) return null;
  const n = resp.season_games_scored;
  return `Season in progress: ${n} ${n === 1 ? 'game' : 'games'}`;
}

export interface HashNote {
  ballHash: 'L' | 'M' | 'R' | null;
  charted: boolean;
  tied: boolean;
  boxText: string | null;
  label: string;
  ballLabel: string;
}

export function hashNote(charting: ChartingSummary | null | undefined): HashNote {
  const boxText =
    charting && charting.box_avg != null && charting.box_n > 0
      ? `Average defenders in box: ${charting.box_avg.toFixed(1)} (${charting.box_n} plays charted).`
      : null;
  if (charting?.hash_tied) {
    return {
      ballHash: 'M',
      charted: true,
      tied: true,
      boxText,
      label: 'Ball spot: hashes evenly split (middle shown).',
      ballLabel: 'Ball spot: hashes evenly split (middle shown).',
    };
  }
  const h = charting?.most_common_hash ?? null;
  if (h) {
    const label = `Ball spot: most common charted hash (${h}).`;
    return { ballHash: h, charted: true, tied: false, boxText, label, ballLabel: label };
  }
  return {
    ballHash: null,
    charted: false,
    tied: false,
    boxText,
    label: 'Illustrative: hash/box not charted.',
    ballLabel: 'Ball spot: not charted',
  };
}

export type FieldViewRole = 'passer' | 'receiver' | 'rusher';

export function fieldViewRole(positionAbbr: string | null | undefined): FieldViewRole | null {
  switch ((positionAbbr ?? '').trim().toUpperCase()) {
    case 'QB':
      return 'passer';
    case 'WR':
    case 'TE':
      return 'receiver';
    case 'RB':
    case 'FB':
      return 'rusher';
    default:
      return null;
  }
}
