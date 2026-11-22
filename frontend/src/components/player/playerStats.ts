import type { PlayerSport, StatBlock } from '../../api/client';

export interface StatCol {
  key: string; // key into averages/totals/derived or a gamelog row
  label: string;
  pct?: boolean; // 0-1 ratio rendered as percent
}

export const NBA_LOG_COLS: StatCol[] = [
  { key: 'min', label: 'MIN' },
  { key: 'pts', label: 'PTS' },
  { key: 'reb', label: 'REB' },
  { key: 'ast', label: 'AST' },
  { key: 'stl', label: 'STL' },
  { key: 'blk', label: 'BLK' },
  { key: 'tov', label: 'TO' },
  { key: 'fg', label: 'FG' },
  { key: 'fg3', label: '3PT' },
  { key: 'ft', label: 'FT' },
  { key: 'plus_minus', label: '+/-' },
];

export interface NflGroup {
  name: string;
  cols: StatCol[];
}

export const NFL_GROUPS: NflGroup[] = [
  {
    name: 'Passing',
    cols: [
      { key: 'pass_cmp', label: 'CMP' },
      { key: 'pass_att', label: 'ATT' },
      { key: 'pass_yds', label: 'YDS' },
      { key: 'pass_td', label: 'TD' },
      { key: 'pass_int', label: 'INT' },
      { key: 'pass_sacks', label: 'SCK' },
      { key: 'pass_rating', label: 'RTG' },
    ],
  },
  {
    name: 'Rushing',
    cols: [
      { key: 'rush_att', label: 'CAR' },
      { key: 'rush_yds', label: 'YDS' },
      { key: 'rush_td', label: 'TD' },
      { key: 'rush_long', label: 'LNG' },
    ],
  },
  {
    name: 'Receiving',
    cols: [
      { key: 'rec', label: 'REC' },
      { key: 'rec_tgts', label: 'TGT' },
      { key: 'rec_yds', label: 'YDS' },
      { key: 'rec_td', label: 'TD' },
      { key: 'rec_long', label: 'LNG' },
    ],
  },
  {
    name: 'Defense',
    cols: [
      { key: 'def_tot', label: 'TOT' },
      { key: 'def_solo', label: 'SOLO' },
      { key: 'def_sacks', label: 'SCK' },
      { key: 'def_tfl', label: 'TFL' },
      { key: 'def_pd', label: 'PD' },
      { key: 'def_int', label: 'INT' },
      { key: 'def_ff', label: 'FF' },
    ],
  },
  { name: 'Fumbles', cols: [{ key: 'fum_lost', label: 'FUM LST' }] },
  {
    name: 'Kicking',
    cols: [
      { key: 'kick_fgm', label: 'FGM' },
      { key: 'kick_fga', label: 'FGA' },
      { key: 'kick_xpm', label: 'XPM' },
      { key: 'kick_xpa', label: 'XPA' },
      { key: 'kick_pts', label: 'PTS' },
    ],
  },
];

const col = (key: string, label: string, pct = false): StatCol => ({ key, label, pct });

const NFL_STRIPS: Record<string, StatCol[]> = {
  QB: [col('pass_cmp', 'CMP'), col('pass_att', 'ATT'), col('pass_yds', 'YDS'), col('pass_td', 'TD'), col('pass_int', 'INT'), col('rush_yds', 'RUSH YDS')],
  RB: [col('rush_att', 'CAR'), col('rush_yds', 'YDS'), col('rush_td', 'TD'), col('rec', 'REC'), col('rec_yds', 'REC YDS'), col('rec_td', 'REC TD')],
  WR: [col('rec', 'REC'), col('rec_tgts', 'TGT'), col('rec_yds', 'YDS'), col('rec_td', 'TD'), col('rush_yds', 'RUSH YDS')],
  TE: [col('rec', 'REC'), col('rec_tgts', 'TGT'), col('rec_yds', 'YDS'), col('rec_td', 'TD')],
  DEF: [col('def_tot', 'TOT'), col('def_solo', 'SOLO'), col('def_sacks', 'SCK'), col('def_tfl', 'TFL'), col('def_pd', 'PD'), col('def_int', 'INT')],
  K: [col('kick_fgm', 'FGM'), col('kick_fga', 'FGA'), col('kick_xpm', 'XPM'), col('kick_xpa', 'XPA'), col('kick_pts', 'PTS')],
};
const DEF_POS = new Set(['DE', 'DT', 'NT', 'DL', 'LB', 'ILB', 'OLB', 'MLB', 'CB', 'S', 'FS', 'SS', 'DB']);

export const NBA_STRIP: StatCol[] = [
  col('pts', 'PTS'),
  col('reb', 'REB'),
  col('ast', 'AST'),
  col('stl', 'STL'),
  col('blk', 'BLK'),
  col('fg_pct', 'FG%', true),
  col('fg3_pct', '3P%', true),
  col('min', 'MIN'),
];

export const MLB_BAT_COLS: StatCol[] = [
  { key: 'bat_ab', label: 'AB' },
  { key: 'bat_r', label: 'R' },
  { key: 'bat_h', label: 'H' },
  { key: 'bat_2b', label: '2B' },
  { key: 'bat_3b', label: '3B' },
  { key: 'bat_hr', label: 'HR' },
  { key: 'bat_rbi', label: 'RBI' },
  { key: 'bat_bb', label: 'BB' },
  { key: 'bat_so', label: 'SO' },
  { key: 'bat_sb', label: 'SB' },
];

export const MLB_PIT_COLS: StatCol[] = [
  { key: 'pit_outs', label: 'IP' },
  { key: 'pit_h', label: 'H' },
  { key: 'pit_r', label: 'R' },
  { key: 'pit_er', label: 'ER' },
  { key: 'pit_bb', label: 'BB' },
  { key: 'pit_k', label: 'K' },
  { key: 'pit_hr', label: 'HR' },
  { key: 'pit_pitches', label: 'PC' },
];

/** Grouped like NFL: batting/pitching; log columns keep only groups/columns with data. */
export const MLB_GROUPS: NflGroup[] = [
  { name: 'Batting', cols: MLB_BAT_COLS },
  { name: 'Pitching', cols: MLB_PIT_COLS },
];

/** Grouped (non-fixed) sports and their column groups. */
export const GROUPED_SPORTS: Partial<Record<PlayerSport, NflGroup[]>> = {
  nfl: NFL_GROUPS,
  mlb: MLB_GROUPS,
};

export const MLB_PITCHER_POS = new Set(['SP', 'RP', 'P', 'CL']);
export const isMlbPitcher = (pos: string | null | undefined): boolean =>
  MLB_PITCHER_POS.has((pos ?? '').toUpperCase());

const MLB_HIT_STRIP: StatCol[] = [
  col('avg', 'AVG'), col('obp', 'OBP'), col('slg', 'SLG'), col('ops', 'OPS'),
  col('bat_hr', 'HR'), col('bat_rbi', 'RBI'), col('bat_h', 'H'), col('bat_ab', 'AB'),
  col('bat_bb', 'BB'), col('bat_so', 'SO'),
];
const MLB_PIT_STRIP: StatCol[] = [
  col('pit_outs', 'IP'), col('era', 'ERA'), col('whip', 'WHIP'),
  col('pit_k', 'K'), col('pit_bb', 'BB'), col('pit_h', 'H'),
];
/** Compact split-row columns. */
const MLB_HIT_SPLIT: StatCol[] = [
  col('bat_ab', 'AB'), col('bat_h', 'H'), col('bat_hr', 'HR'), col('bat_rbi', 'RBI'), col('avg', 'AVG'), col('ops', 'OPS'),
];
const MLB_PIT_SPLIT: StatCol[] = [col('pit_outs', 'IP'), col('era', 'ERA'), col('pit_k', 'K'), col('whip', 'WHIP')];

export function splitCols(sport: PlayerSport, pos: string | null): StatCol[] {
  if (sport !== 'mlb') return stripCols(sport, pos);
  return isMlbPitcher(pos) ? MLB_PIT_SPLIT : MLB_HIT_SPLIT;
}

/** MLB shows season totals + rates (counting stats per game are meaningless for hitters/pitchers). */
export const usesTotals = (sport: PlayerSport): boolean => sport === 'mlb';

export function stripCols(sport: PlayerSport, pos: string | null): StatCol[] {
  if (!GROUPED_SPORTS[sport]) return NBA_STRIP;
  if (sport === 'mlb') return isMlbPitcher(pos) ? MLB_PIT_STRIP : MLB_HIT_STRIP;
  let p = (pos ?? '').toUpperCase();
  if (p === 'FB' || p === 'HB') p = 'RB';
  if (p === 'PK') p = 'K';
  if (DEF_POS.has(p)) p = 'DEF';
  return NFL_STRIPS[p] ?? NFL_STRIPS.WR;
}

/** Look up a stat across averages, then derived. */
export function statValue(key: string, ...blocks: (StatBlock | undefined)[]): number | null {
  for (const b of blocks) {
    const v = b?.[key];
    if (v !== undefined && v !== null) return v;
  }
  return null;
}

/** Outs -> baseball innings notation: 20 -> "6.2". */
export function fmtInnings(outs: number | null | undefined): string {
  if (outs === null || outs === undefined) return '-';
  const o = Math.round(outs);
  return `${Math.floor(o / 3)}.${o % 3}`;
}

/** Rate stats: decimals 3 drops the leading zero (.287); otherwise fixed. */
export function fmtRate(v: number | null | undefined, decimals: number): string {
  if (v === null || v === undefined) return '-';
  const t = v.toFixed(decimals);
  return decimals === 3 && v < 1 && v >= 0 ? t.replace(/^0/, '') : t;
}

const RATE_DECIMALS: Record<string, number> = { avg: 3, obp: 3, slg: 3, ops: 3, era: 2, whip: 2, k_per_9: 2 };

export function fmtStat(v: number | null | undefined, c?: StatCol): string {
  if (v === null || v === undefined) return '-';
  if (c?.key === 'pit_outs') return fmtInnings(v);
  if (c && c.key in RATE_DECIMALS) return fmtRate(v, RATE_DECIMALS[c.key]);
  if (c?.pct) return `${(v * 100).toFixed(1)}%`;
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

/** Per-game made-attempted cell, e.g. fgm/fga -> "7-15". */
export function madeAtt(row: Record<string, any>, made: string, att: string): string {
  const m = row[made];
  const a = row[att];
  if (m == null || a == null) return '-';
  return `${m}-${a}`;
}

/** Compact, unambiguous labels for stat keys (used by game-page player cards). */
const KEY_LABELS: Record<string, string> = {
  min: 'MIN', pts: 'PTS', reb: 'REB', ast: 'AST', stl: 'STL', blk: 'BLK',
  pass_cmp: 'CMP', pass_att: 'ATT', pass_yds: 'PASS YDS', pass_td: 'PASS TD', pass_int: 'INT',
  rush_att: 'CAR', rush_yds: 'RUSH YDS', rush_td: 'RUSH TD',
  rec: 'REC', rec_tgts: 'TGT', rec_yds: 'REC YDS', rec_td: 'REC TD',
  def_tot: 'TOT', def_solo: 'SOLO', def_sacks: 'SCK', def_tfl: 'TFL', def_pd: 'PD', def_int: 'INT',
  kick_fgm: 'FGM', kick_fga: 'FGA', kick_xpm: 'XPM', kick_xpa: 'XPA', kick_pts: 'PTS',
  bat_ab: 'AB', bat_h: 'H', bat_hr: 'HR', bat_rbi: 'RBI', bat_bb: 'BB', bat_so: 'SO', bat_r: 'R',
  pit_outs: 'IP', pit_er: 'ER', pit_k: 'K', pit_bb: 'BB', pit_h: 'H',
};
export const keyLabel = (key: string): string => KEY_LABELS[key] ?? key.toUpperCase();

export function seasonLabelFor(profileLabels: { season: number; label: string }[], season: number): string {
  return profileLabels.find((s) => s.season === season)?.label ?? String(season);
}
