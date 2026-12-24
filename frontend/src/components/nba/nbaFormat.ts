// NBA label helpers only (UI-SPEC Copywriting). Number formatting stays in the shared axFormat.ts.

import { sampleLine } from '../analytics/axFormat';
import type { NbaSource, SeasonOnlyGroup } from '../../api/nbaAnalytics';

const COHORT_WORDS: Record<string, [singular: string, plural: string]> = {
  G: ['guard', 'guards'],
  F: ['forward', 'forwards'],
  C: ['center', 'centers'],
};

// ESPN position abbreviations fold to the same three groups the API uses.
const POSITION_TO_GROUP: Record<string, string> = {
  PG: 'G',
  SG: 'G',
  G: 'G',
  SF: 'F',
  PF: 'F',
  F: 'F',
  C: 'C',
  GUARD: 'G',
  FORWARD: 'F',
  CENTER: 'C',
};

/**
 * Position cohort word: `guard` for chips, `guards` for cohort lines. Falls back to
 * `player` / `players` when the position is unknown.
 */
export function cohortWord(position: string | null | undefined, plural = false): string {
  const group = position ? POSITION_TO_GROUP[position.trim().toUpperCase()] : undefined;
  const words = group ? COHORT_WORDS[group] : undefined;
  if (!words) return plural ? 'players' : 'player';
  return plural ? words[1] : words[0];
}

/** "2025-26" from the ESPN season label the API sends; falls back to the end year, or ''. */
export function seasonLabelText(label: string | null | undefined, season?: number | null): string {
  if (label && /^\d{4}-\d{2}$/.test(label.trim())) return label.trim();
  if (typeof season === 'number' && Number.isFinite(season)) {
    return `${season - 1}-${String(season).slice(-2)}`;
  }
  return '';
}

const SEASON_ONLY_NAMES: Record<SeasonOnlyGroup, string> = {
  onoff: 'On/off',
  lineups: 'Lineups',
  shots: 'Shot charts',
};

// Fixed display order, whatever order the API lists the flags in.
const SEASON_ONLY_ORDER: SeasonOnlyGroup[] = ['onoff', 'lineups', 'shots'];

/**
 * Season-only note built from the API flags: `On/off is season-only.` for one item,
 * `On/off and lineups are season-only.` for two, `On/off, lineups and shot charts are season-only.`
 * for three. Returns '' when no group is flagged.
 */
export function seasonOnlyNote(flags: readonly SeasonOnlyGroup[] | null | undefined): string {
  const present = SEASON_ONLY_ORDER.filter((g) => flags?.includes(g));
  if (present.length === 0) return '';
  const names = present.map((g, i) => (i === 0 ? SEASON_ONLY_NAMES[g] : SEASON_ONLY_NAMES[g].toLowerCase()));
  const list =
    names.length === 1 ? names[0] : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
  return `${list} ${names.length === 1 ? 'is' : 'are'} season-only.`;
}

/** `Source: stats.nba.com` / `Source: our calculation (v1) from ESPN box scores.` */
export function sourceLine(source: NbaSource, calcVersion?: number | null): string {
  if (source === 'nba_stats') return 'Source: stats.nba.com';
  const v = typeof calcVersion === 'number' ? calcVersion : 1;
  return `Source: our calculation (v${v}) from ESPN box scores.`;
}

/** Source line of the shot profile. */
export function shotSourceLine(source: string | null | undefined): string {
  return source === 'espn' ? 'Source: ESPN play-by-play, zones by our calculation.' : sourceLine('nba_stats');
}

const NAME_SUFFIXES = new Set(['jr', 'jr.', 'sr', 'sr.', 'ii', 'iii', 'iv', 'v']);

/**
 * Last name for lineup rows and the `Lineups with {Last name}` title: `Tatum` from `Jayson Tatum`, and
 * `Jackson Jr.` from `Jaren Jackson Jr.` (a generational suffix stays with the surname).
 */
export function lastName(fullName: string | null | undefined): string {
  const parts = (fullName ?? '').trim().split(/\s+/).filter(Boolean);
  if (parts.length <= 1) return parts[0] ?? '';
  const last = parts[parts.length - 1];
  return NAME_SUFFIXES.has(last.toLowerCase()) && parts.length >= 3 ? `${parts[parts.length - 2]} ${last}` : last;
}

/** D-08 sample line with a thousands separator: `n=6,812 possessions`; singular at 1. */
export function nbaSampleLine(n: number | null | undefined, nUnit?: string | null): string {
  if (typeof n !== 'number' || !Number.isFinite(n)) return '';
  const base = sampleLine(n, nUnit);
  // sampleLine prints the raw count; swap it for the grouped one.
  return n >= 1000 ? base.replace(`n=${n}`, `n=${n.toLocaleString('en-US')}`) : base;
}

/** True when a finite points gap rounds to 0.0, the one case `formatPts` prints without an arrow (IN-04). */
export function isLevelPts(pts: number | null | undefined): boolean {
  return typeof pts === 'number' && Number.isFinite(pts) && Math.round(Math.abs(pts) * 10) / 10 === 0;
}

/**
 * Hex-only gap text. The input is percentage POINTS (hexbin's deltaPts, already multiplied by 100), never a
 * fraction, and this function never multiplies by 100. `formatDelta` in axFormat.ts stays for Phase 24 and takes
 * fractions. Glyph plus ASCII sign carry the direction; one decimal; a gap that rounds to 0.0 has no arrow.
 */
export function formatPts(pts: number | null | undefined): string | null {
  if (typeof pts !== 'number' || !Number.isFinite(pts)) return null;
  if (isLevelPts(pts)) return '0.0 pts, level with league';
  const rounded = Math.round(Math.abs(pts) * 10) / 10;
  return pts > 0 ? `▲ +${rounded.toFixed(1)} pts` : `▼ -${rounded.toFixed(1)} pts`;
}
