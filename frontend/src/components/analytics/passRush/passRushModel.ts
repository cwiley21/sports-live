import type { PassRushBucket, PassRushBucketKey, PassRushResponse } from '../../../api/nflAnalytics';
import { hashNote, type HashNote } from '../fieldViews/fieldViewModel';
import { ballSpotLateral } from '../fieldViews/HashBoxNote';

export const SMALL_SAMPLE_DROPBACKS = 30;
export const FTN_FIRST_SEASON = 2022;

/** FTN-charted seasons, ascending: FTN_FIRST_SEASON through `lastSeason` (default: current year). */
export function ftnSeasons(lastSeason: number = new Date().getFullYear()): number[] {
  const list: number[] = [];
  for (let y = FTN_FIRST_SEASON; y <= lastSeason; y++) list.push(y);
  return list;
}

export const DISCLAIMER = 'Observed splits. They do not show why the rates differ.';
export const SMALL_SAMPLE_FOOTNOTE =
  'Fewer than 30 dropbacks. This is a stability flag, not a significance test.';

export type PassRushKind = 'defense' | 'offense' | 'qb';

/** Completions divided by attempts. Never divided by dropbacks. Null when not computable. */
export function completionRate(b: PassRushBucket | undefined | null): number | null {
  if (!b || b.attempts == null || b.completions == null || b.attempts <= 0) return null;
  return b.completions / b.attempts;
}

/** Rate difference (fraction) to signed percentage points, one decimal, ASCII hyphen minus. */
export function formatPts(diffFraction: number | null | undefined): string | null {
  if (diffFraction == null || !Number.isFinite(diffFraction)) return null;
  const fixed = Math.abs(diffFraction * 100).toFixed(1);
  if (Number(fixed) === 0) return '0.0 pts';
  return `${diffFraction < 0 ? '-' : '+'}${fixed} pts`;
}

export function formatRatePct(rate: number | null | undefined): string | null {
  if (rate == null || !Number.isFinite(rate)) return null;
  return `${(rate * 100).toFixed(1)}%`;
}

export function formatEpa(v: number | null | undefined): string | null {
  if (v == null || !Number.isFinite(v)) return null;
  const fixed = Math.abs(v).toFixed(2);
  if (Number(fixed) === 0) return '0.00';
  return `${v < 0 ? '-' : '+'}${fixed}`;
}

export interface PassRushPanel {
  key: PassRushBucketKey;
  titleText: string;
  rate: number | null;
  rateText: string | null;
  dropbacks: number | null;
  attempts: number | null;
  completions: number | null;
  leagueRate: number | null;
  leagueRateText: string | null;
  vsLeaguePts: string | null;
  epaPerDropback: string | null;
  small: boolean;
}

export interface PassRushHeadline {
  text: string;
  pts: string;
  label: string;
  small: boolean;
  note: string | null;
}

export type PassRushView =
  | { kind: 'not_charted'; message: string }
  | { kind: 'unavailable'; message: string }
  | { kind: 'empty'; heading: string; body: string }
  | {
      kind: 'ready';
      four: PassRushPanel;
      fivePlus: PassRushPanel;
      headline: PassRushHeadline | null;
      footnote: string | null;
      sourceNote: string | null;
      smallSampleFootnote: string | null;
      disclaimer: string;
      summary: string | null;
      ftn: boolean;
      hash: HashNote;
      ballLateral: number;
    };

const find = (list: PassRushBucket[], key: PassRushBucketKey) => list.find((b) => b.key === key);
const n = (v: number | null | undefined) => v ?? 0;
/** A count for prose. A missing count is "not charted", never 0. */
const count = (v: number | null | undefined) => (v == null ? 'not charted' : String(v));

function panel(key: '4' | '5_plus', title: string, resp: PassRushResponse): PassRushPanel {
  const b = find(resp.buckets, key);
  const lg = find(resp.league, key);
  const rate = completionRate(b);
  const leagueRate = completionRate(lg);
  const dropbacks = b?.dropbacks ?? null;
  return {
    key,
    titleText: title,
    rate,
    rateText: formatRatePct(rate),
    dropbacks,
    attempts: b?.attempts ?? null,
    completions: b?.completions ?? null,
    leagueRate,
    leagueRateText: formatRatePct(leagueRate),
    vsLeaguePts: rate != null && leagueRate != null ? formatPts(rate - leagueRate) : null,
    epaPerDropback: formatEpa(b?.epa_per_dropback),
    small: dropbacks == null || dropbacks < SMALL_SAMPLE_DROPBACKS,
  };
}

export function buildPassRushView(
  resp: PassRushResponse,
  opts: { subjectLabel: string; kind: PassRushKind },
): PassRushView {
  const { season } = resp;
  const label = opts.subjectLabel;

  if (!resp.available) {
    const notYet = resp.last_completed_season == null || season > resp.last_completed_season;
    return {
      kind: 'unavailable',
      message: notYet
        ? `${season} data is not available yet.`
        : `${label} has no dropbacks charted for ${season}.`,
    };
  }
  if (season < FTN_FIRST_SEASON) {
    return { kind: 'not_charted', message: 'Rusher counts are charted from 2022.' };
  }
  const b4 = find(resp.buckets, '4');
  const b5 = find(resp.buckets, '5_plus');
  if (resp.total.dropbacks === 0 || (n(b4?.dropbacks) === 0 && n(b5?.dropbacks) === 0)) {
    return {
      kind: 'empty',
      heading: 'No pass-rush split for this season',
      body: `No dropbacks are charted for ${label} in ${season}. Pick another season from the list.`,
    };
  }

  const four = panel('4', '4 rushers', resp);
  const fivePlus = panel('5_plus', '5 or more rushers', resp);

  let headline: PassRushHeadline | null = null;
  if (four.rate != null && fivePlus.rate != null) {
    const pts = formatPts(fivePlus.rate - four.rate)!;
    const small = four.small || fivePlus.small;
    headline = {
      text: `5+ vs 4 rushers: ${pts}`,
      pts,
      label: '5+ vs 4 rushers',
      small,
      note: small
        ? `Difference uses a small sample: ${count(fivePlus.dropbacks)} and ${count(four.dropbacks)} dropbacks.`
        : null,
    };
  }

  const three = find(resp.buckets, '3_or_fewer')?.dropbacks ?? null;
  const none = find(resp.buckets, 'not_charted')?.dropbacks ?? null;
  const notShown = [
    three != null && three > 0 ? `${three} dropbacks with 3 or fewer rushers` : null,
    none != null && none > 0 ? `${none} dropbacks with no rusher count` : null,
  ].filter((x): x is string => x != null);
  const footnote = notShown.length ? `Not shown: ${notShown.join(', ')}.` : null;

  let summary: string | null = null;
  if (fivePlus.rateText && fivePlus.leagueRateText && fivePlus.vsLeaguePts) {
    summary =
      opts.kind === 'defense'
        ? `${label} defense with 5+ rushers: ${fivePlus.rateText} completions allowed (league ${fivePlus.leagueRateText}), ${fivePlus.vsLeaguePts}.`
        : `${label} against 5+ rushers: ${fivePlus.rateText} completions (league ${fivePlus.leagueRateText}), ${fivePlus.vsLeaguePts}.`;
  }

  const hash = hashNote(resp.charting);
  const ch = resp.charting;
  const chartingFtn = !!ch && (ch.box_n > 0 || [ch.hash_l, ch.hash_m, ch.hash_r].some((c) => c != null && c > 0));
  return {
    kind: 'ready',
    four,
    fivePlus,
    headline,
    footnote,
    sourceNote: resp.source_note ?? null,
    smallSampleFootnote: four.small || fivePlus.small ? SMALL_SAMPLE_FOOTNOTE : null,
    disclaimer: DISCLAIMER,
    summary,
    ftn: resp.attribution.ftn || chartingFtn,
    hash,
    ballLateral: ballSpotLateral(hash.ballHash),
  };
}
