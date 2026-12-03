// Pure view model for the coverage-aware pass-rush block (COV-03). No React, no fetching.
// All numbers and copy shown by the coverage UI are computed here. Wording is observed-only.
import type {
  CoverageBucket,
  CoverageBucketKey,
  CoverageItem,
  CoverageRushResponse,
} from '../../../api/nflAnalytics';
import { COVERAGE_SHELL_LABELS, isShellKey } from '../../../viz';
import { hashNote, type HashNote } from '../fieldViews/fieldViewModel';
import { ballSpotLateral } from '../fieldViews/HashBoxNote';
import {
  DISCLAIMER,
  SMALL_SAMPLE_DROPBACKS,
  SMALL_SAMPLE_FOOTNOTE,
  formatEpa,
  formatPts,
  formatRatePct,
} from './passRushModel';

export interface CoverageTab {
  id: string;
  label: string;
  usageText: string | null;
  usageShare: number | null;
}

const TOP_N = 3;

const wholePct = (share: number) => `${Math.round(share * 100)}%`;

/** Shell coverages ordered by dropbacks (ties by key); the first TOP_N are tabs. */
function topShellItems(resp: CoverageRushResponse): CoverageItem[] {
  return resp.coverages
    .filter((c) => isShellKey(c.key))
    .slice()
    .sort((a, b) => b.dropbacks - a.dropbacks || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0))
    .slice(0, TOP_N);
}

export function otherKeysOf(resp: CoverageRushResponse): string[] {
  const top = new Set(topShellItems(resp).map((c) => c.key));
  return resp.coverages.filter((c) => !top.has(c.key)).map((c) => c.key);
}

export function buildCoverageTabs(resp: CoverageRushResponse | undefined): CoverageTab[] {
  if (!resp) return [];
  const tabs: CoverageTab[] = [{ id: 'all', label: 'All coverages', usageText: null, usageShare: null }];
  for (const c of topShellItems(resp)) {
    tabs.push({
      id: c.key,
      label: c.man_zone ? `${c.label} (${c.man_zone})` : c.label,
      usageText: c.usage_share == null ? null : wholePct(c.usage_share),
      usageShare: c.usage_share,
    });
  }
  const otherKeys = new Set(otherKeysOf(resp));
  const others = resp.coverages.filter((c) => otherKeys.has(c.key));
  if (others.length > 0) {
    const share = others.some((c) => c.usage_share != null)
      ? others.reduce((s, c) => s + (c.usage_share ?? 0), 0)
      : null;
    tabs.push({ id: 'other', label: 'Other', usageText: share == null ? null : wholePct(share), usageShare: share });
  }
  return tabs;
}

/** All is the answer for an absent or unknown value. */
export function resolveCoverageTab(param: string, tabs: CoverageTab[]): string {
  const m = /^top([1-3])$/.exec(param);
  if (m) {
    const t = tabs.filter((x) => x.id !== 'all' && x.id !== 'other')[Number(m[1]) - 1];
    return t ? t.id : 'all';
  }
  if (param && param !== 'all' && tabs.some((t) => t.id === param)) return param;
  return 'all';
}

function bucketOf(item: CoverageItem, key: CoverageBucketKey): CoverageBucket | undefined {
  return item.buckets.find((b) => b.key === key);
}

/** Share of the coverage's rusher-charted dropbacks (3 or fewer, 4, 5 or more) that sent 5 or more. */
function fivePlusShare(item: CoverageItem): number | null {
  const d = (k: CoverageBucketKey) => bucketOf(item, k)?.dropbacks ?? 0;
  const denom = d('3_or_fewer') + d('4') + d('5_plus');
  return denom > 0 ? d('5_plus') / denom : null;
}

/**
 * Value for the coverage season select: what the server actually served. A deep-linked season
 * that is not an option (or fell back) must never leave the select showing a stale or blank value.
 */
export function coverageSelectValue(resp: CoverageRushResponse): number | 'total' {
  return resp.scope === 'total' ? 'total' : resp.season;
}

/** Note beside the coverage tabs: what the tab percentages are out of, and how many dropbacks lack a label. */
export function buildTabsNote(resp: CoverageRushResponse | undefined): string | null {
  if (!resp || !resp.coverages.length) return null;
  const base = 'Tab percentages are shares of labelled dropbacks.';
  return resp.unlabelled_dropbacks > 0
    ? `${base} ${resp.unlabelled_dropbacks} dropbacks without a coverage label are not included.`
    : base;
}

export function buildUsageHeadline(
  resp: CoverageRushResponse,
  teamLabel: string,
  side: 'defense' | 'offense',
): string | null {
  const top = topShellItems(resp)[0] ?? resp.coverages.slice().sort((a, b) => b.dropbacks - a.dropbacks)[0];
  if (!top || top.usage_share == null) return null;
  const five = fivePlusShare(top);
  if (five == null) return null;
  const usage = wholePct(top.usage_share);
  return side === 'defense'
    ? `${teamLabel} plays ${top.label} on ${usage} of labelled dropbacks and sends 5 or more on ${wholePct(five)} of rusher-charted dropbacks.`
    : `${teamLabel} faced ${top.label} on ${usage} of labelled dropbacks and saw 5 or more on ${wholePct(five)} of rusher-charted dropbacks.`;
}


// ---- Coverage view ----

type CellKey = '4' | '5_plus';

/** Summed counts for one rusher bucket over one or more coverages. Null means no data at all. */
interface Cell {
  dropbacks: number | null;
  attempts: number | null;
  completions: number | null;
  sacks: number | null;
  interceptions: number | null;
  epaSum: number | null;
}

const addNullable = (a: number | null, v: number | null | undefined): number | null =>
  v == null ? a : (a ?? 0) + v;

function combine(items: CoverageItem[], key: CoverageBucketKey, league: boolean): Cell {
  const cell: Cell = { dropbacks: null, attempts: null, completions: null, sacks: null, interceptions: null, epaSum: null };
  for (const it of items) {
    const bk = (league ? it.league_buckets : it.buckets).find((x) => x.key === key);
    if (!bk) continue;
    cell.dropbacks = addNullable(cell.dropbacks, bk.dropbacks);
    cell.attempts = addNullable(cell.attempts, bk.attempts);
    cell.completions = addNullable(cell.completions, bk.completions);
    cell.sacks = addNullable(cell.sacks, bk.sacks);
    cell.interceptions = addNullable(cell.interceptions, bk.interceptions);
    cell.epaSum = addNullable(cell.epaSum, bk.epa_sum);
  }
  return cell;
}

const rateOf = (c: Cell): number | null =>
  c.attempts != null && c.completions != null && c.attempts > 0 ? c.completions / c.attempts : null;

const perDropback = (n: number | null, d: number | null): string | null =>
  n != null && d != null && d > 0 ? formatRatePct(n / d) : null;

const noun = (n: number, word: string, rate: string | null) =>
  rate ? `${n} ${word} · ${rate} of dropbacks` : `${n} ${word}`;

/** "▲ +4.1 pts vs league", "▼ -2.3 pts vs league", or "0.0 pts vs league". Null when either rate is missing. */
function signedPts(diff: number | null): string | null {
  const pts = formatPts(diff);
  if (pts == null) return null;
  if (pts.startsWith('+')) return `▲ ${pts}`;
  if (pts.startsWith('-')) return `▼ ${pts}`;
  return pts;
}

export interface CoveragePanel {
  key: CellKey;
  notCharted: boolean;
  notChartedText: string | null;
  titleText: string;
  countLine: string;
  rate: number | null;
  rateText: string | null;
  attempts: number | null;
  completions: number | null;
  attemptsText: string | null;
  sacks: number | null;
  sacksText: string | null;
  interceptions: number | null;
  interceptionsText: string | null;
  dropbacks: number | null;
  leagueRate: number | null;
  leagueRateText: string | null;
  vsLeague: string | null;
  epaText: string | null;
  small: boolean;
}

export interface CoverageHeadline {
  text: string;
  pts: string;
  label: string;
  small: boolean;
  note: string | null;
}

export type CoverageView =
  | { kind: 'not_charted'; message: string }
  | { kind: 'unavailable'; message: string }
  | { kind: 'empty'; message: string }
  | {
      kind: 'ready';
      tab: string;
      coverageLabel: string;
      isOther: boolean;
      otherList: string | null;
      mixNote: string | null;
      fallbackNote: string | null;
      unlabelledNote: string | null;
      seasonLabel: string;
      sourceNote: string | null;
      smallSampleFootnote: string | null;
      notShownFootnote: string | null;
      disclaimer: string;
      ftn: boolean;
      hash: HashNote;
      ballLateral: number;
      four: CoveragePanel;
      fivePlus: CoveragePanel;
      headline: CoverageHeadline | null;
    };

const NOT_CHARTED_TEXT = 'not charted';

function buildPanel(key: CellKey, items: CoverageItem[]): CoveragePanel {
  const titleText = key === '4' ? '4 rushers' : '5 or more rushers';
  const countLine = key === '4' ? '7 in coverage' : '6 in coverage';
  // A coverage with no charted dropbacks contributes nothing, so it can never read as 0.
  const charted = items.filter((i) => i.charted_dropbacks > 0);
  const cell = combine(charted, key, false);
  const lg = combine(charted, key, true);
  if (charted.length === 0 || cell.dropbacks == null) {
    return {
      key, notCharted: true, notChartedText: NOT_CHARTED_TEXT, titleText, countLine,
      rate: null, rateText: null, attempts: null, completions: null, attemptsText: null,
      sacks: null, sacksText: null, interceptions: null, interceptionsText: null,
      dropbacks: null, leagueRate: null, leagueRateText: null, vsLeague: null, epaText: null, small: false,
    };
  }
  const rate = rateOf(cell);
  const leagueRate = rateOf(lg);
  const epa =
    cell.epaSum != null && cell.dropbacks > 0 ? formatEpa(cell.epaSum / cell.dropbacks) : null;
  return {
    key,
    notCharted: false,
    notChartedText: null,
    titleText,
    countLine,
    rate,
    rateText: formatRatePct(rate),
    attempts: cell.attempts,
    completions: cell.completions,
    attemptsText:
      cell.completions != null && cell.attempts != null ? `${cell.completions} of ${cell.attempts} attempts` : null,
    sacks: cell.sacks,
    sacksText: cell.sacks == null ? null : noun(cell.sacks, 'sacks', perDropback(cell.sacks, cell.dropbacks)),
    interceptions: cell.interceptions,
    interceptionsText:
      cell.interceptions == null
        ? null
        : noun(cell.interceptions, 'interceptions', perDropback(cell.interceptions, cell.dropbacks)),
    dropbacks: cell.dropbacks,
    leagueRate,
    leagueRateText: formatRatePct(leagueRate),
    vsLeague:
      rate != null && leagueRate != null ? `${signedPts(rate - leagueRate)} vs league` : null,
    epaText: epa == null ? null : `EPA/dropback ${epa}`,
    small: cell.dropbacks < SMALL_SAMPLE_DROPBACKS,
  };
}

function seasonText(resp: CoverageRushResponse): string {
  if (resp.scope === 'total') {
    const r = resp.season_range;
    const cs = resp.coverage_seasons;
    if (r) return `${r.from}-${r.to}`;
    if (cs.length) return `${Math.min(...cs)}-${Math.max(...cs)}`;
    return String(resp.season);
  }
  return String(resp.season);
}

export function buildCoverageView(
  resp: CoverageRushResponse,
  tabId: string,
  opts: { subjectLabel: string; otherKeys?: string[] },
): CoverageView {
  const label = opts.subjectLabel;
  if (!resp.labels_charted) {
    const first = resp.coverage_seasons.length ? Math.min(...resp.coverage_seasons) : null;
    return {
      kind: 'not_charted',
      message: first != null ? `Coverage labels are charted from ${first}.` : 'Coverage labels are not charted yet.',
    };
  }
  if (!resp.available) {
    return { kind: 'unavailable', message: `${label} has no coverage split charted for ${resp.season}.` };
  }

  const isOther = tabId === 'other';
  const isAll = tabId === 'all';
  let items: CoverageItem[];
  let coverageLabel: string;
  if (isAll) {
    items = resp.coverages;
    coverageLabel = 'All coverages';
  } else if (isOther) {
    const keys = new Set(opts.otherKeys ?? otherKeysOf(resp));
    items = resp.coverages.filter((c) => keys.has(c.key));
    coverageLabel = 'Other';
  } else {
    items = resp.coverages.filter((c) => c.key === tabId);
    coverageLabel = items[0]?.label ?? (isShellKey(tabId) ? COVERAGE_SHELL_LABELS[tabId] : tabId);
  }
  if (items.length === 0 || items.every((c) => c.dropbacks === 0)) {
    const what = isAll ? 'coverage' : coverageLabel;
    return { kind: 'empty', message: `No ${what} dropbacks for ${label} in ${resp.season}.` };
  }

  const four = buildPanel('4', items);
  const fivePlus = buildPanel('5_plus', items);

  let headline: CoverageHeadline | null = null;
  if (four.rate != null && fivePlus.rate != null) {
    const pts = signedPts(fivePlus.rate - four.rate)!;
    const small = four.small || fivePlus.small;
    headline = {
      text: `5 or more vs 4 rushers: ${pts}`,
      pts,
      label: '5 or more vs 4 rushers',
      small,
      note: small
        ? `Difference uses a small sample: ${fivePlus.dropbacks} and ${four.dropbacks} dropbacks.`
        : null,
    };
  }

  const three = combine(items, '3_or_fewer', false).dropbacks;
  const none = combine(items, 'not_charted', false).dropbacks;
  const parts = [
    three != null && three > 0 ? `${three} dropbacks with 3 or fewer rushers` : null,
    none != null && none > 0 ? `${none} dropbacks with no rusher count` : null,
  ].filter((x): x is string => x != null);

  const man = items.reduce((s, c) => s + c.man_dropbacks, 0);
  const zone = items.reduce((s, c) => s + c.zone_dropbacks, 0);
  const mixNote =
    !isOther && man > 0 && zone > 0
      ? `Man on ${Math.round((man / (man + zone)) * 100)}% and zone on ${Math.round((zone / (man + zone)) * 100)}% of these dropbacks.`
      : null;

  const otherList = isOther
    ? items
        .map((c) => (c.usage_share == null ? c.label : `${c.label} ${(c.usage_share * 100).toFixed(1)}% of labelled dropbacks`))
        .join(' · ')
    : null;

  const seasonLabel = resp.scope === 'total' ? `Total ${seasonText(resp)}` : seasonText(resp);
  const sourceNote =
    resp.scope === 'total'
      ? `${seasonLabel} pools all charted seasons.${resp.source_note ? ` ${resp.source_note}` : ''}`
      : (resp.source_note ?? null);

  const hash = hashNote(resp.charting);
  const ch = resp.charting;
  const chartingFtn = !!ch && (ch.box_n > 0 || [ch.hash_l, ch.hash_m, ch.hash_r].some((c) => c != null && c > 0));

  return {
    kind: 'ready',
    tab: tabId,
    coverageLabel,
    isOther,
    otherList,
    mixNote,
    fallbackNote:
      resp.fell_back && resp.requested_season != null
        ? `Coverage for ${resp.requested_season} isn't published yet. Showing last completed season (${resp.season}).`
        : null,
    unlabelledNote:
      resp.unlabelled_dropbacks > 0 ? `${resp.unlabelled_dropbacks} dropbacks without a coverage label.` : null,
    seasonLabel,
    sourceNote,
    smallSampleFootnote: four.small || fivePlus.small ? SMALL_SAMPLE_FOOTNOTE : null,
    notShownFootnote: parts.length ? `Not shown: ${parts.join(', ')}.` : null,
    disclaimer: DISCLAIMER,
    ftn: resp.attribution.ftn || chartingFtn,
    hash,
    ballLateral: ballSpotLateral(hash.ballHash),
    four,
    fivePlus,
    headline,
  };
}

// ---- Matchup sentence and QB line ----

export function buildMatchupSentence(args: {
  defense: CoverageRushResponse;
  offense: CoverageRushResponse;
  defenseLabel: string;
  subjectLabel: string;
}): string | null {
  const { defense, offense, defenseLabel, subjectLabel } = args;
  let best: { item: CoverageItem; key: CellKey; dropbacks: number } | null = null;
  for (const item of defense.coverages) {
    for (const key of ['4', '5_plus'] as CellKey[]) {
      const d = bucketOf(item, key)?.dropbacks ?? 0;
      if (d > 0 && (best == null || d > best.dropbacks)) best = { item, key, dropbacks: d };
    }
  }
  if (!best) return null;
  const off = offense.coverages.find((c) => c.key === best!.item.key);
  const ob = off && bucketOf(off, best.key);
  const lb = off?.league_buckets.find((x) => x.key === best!.key);
  if (!off || !ob || !ob.attempts || ob.attempts <= 0 || ob.completions == null) return null;
  const rate = formatRatePct(ob.completions / ob.attempts);
  const leagueRate = lb && lb.attempts && lb.completions != null ? formatRatePct(lb.completions / lb.attempts) : null;
  if (rate == null || leagueRate == null) return null;
  const bucketText = best.key === '4' ? '4 rushers' : '5 or more rushers';
  const small = (ob.dropbacks ?? 0) < SMALL_SAMPLE_DROPBACKS ? ' Small sample.' : '';
  return `${defenseLabel}'s most-used look (${best.item.label} with ${bucketText}) is where ${subjectLabel} has completed ${rate} vs a ${leagueRate} league rate, over ${ob.attempts} attempts.${small}`;
}

export function buildQbSeasonTotalLine(resp: CoverageRushResponse, qbLabel: string): string | null {
  const t = resp.total;
  if (!t || t.attempts <= 0) return null;
  const lg = resp.league_total;
  const leagueRate = lg && lg.attempts > 0 ? formatRatePct(lg.completions / lg.attempts) : null;
  const league = leagueRate ? ` League ${leagueRate}.` : '';
  return `${qbLabel} season total (${seasonText(resp)}): ${formatRatePct(t.completions / t.attempts)} completions, ${t.sacks} sacks, ${t.interceptions} interceptions, ${t.dropbacks} dropbacks.${league}`;
}
