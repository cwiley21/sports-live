// Sport registry. Add a sport by adding a single entry here.
export type SportId = 'nfl' | 'nba' | 'mlb';

export interface SportConfig {
  id: SportId;
  label: string;
  apiPrefix: '' | '/nba' | '/mlb';
  slate: 'week' | 'day';
  periodLabel: string;
  hasSituation: boolean;
  regulationPeriods: number;
  periodPrefix: string;
  overtimeStyle: 'ot' | 'extra';
  spreadLabel: string;
  preseasonLabel: string;
  picksExcludedSeasonTypes: number[];
}

export const SPORTS: Record<SportId, SportConfig> = {
  nfl: {
    id: 'nfl', label: 'NFL', apiPrefix: '', slate: 'week', periodLabel: 'Quarter', hasSituation: true,
    regulationPeriods: 4, periodPrefix: 'Q', overtimeStyle: 'ot', spreadLabel: 'Spread',
    preseasonLabel: 'Preseason', picksExcludedSeasonTypes: [],
  },
  nba: {
    id: 'nba', label: 'NBA', apiPrefix: '/nba', slate: 'day', periodLabel: 'Quarter', hasSituation: false,
    regulationPeriods: 4, periodPrefix: 'Q', overtimeStyle: 'ot', spreadLabel: 'Spread',
    preseasonLabel: 'Preseason', picksExcludedSeasonTypes: [],
  },
  mlb: {
    id: 'mlb', label: 'MLB', apiPrefix: '/mlb', slate: 'day', periodLabel: 'Inning', hasSituation: false,
    regulationPeriods: 9, periodPrefix: '', overtimeStyle: 'extra', spreadLabel: 'Run line',
    preseasonLabel: 'Spring Training', picksExcludedSeasonTypes: [1],
  },
};

export const SPORT_ORDER: SportId[] = ['nfl', 'nba', 'mlb'];

export const apiPath = (sport: SportId, path: string): string => `${SPORTS[sport].apiPrefix}${path}`;

/** Shareable game URL. The sport is in the path so a fresh tab knows which API to call. */
export const gamePath = (sport: SportId, gameId: string | number): string =>
  `/games/${sport}/${encodeURIComponent(String(gameId))}`;

export const isSportId = (x: string | undefined): x is SportId => x != null && Object.prototype.hasOwnProperty.call(SPORTS, x);

export function formatPeriod(sport: SportId, period: number): string {
  const cfg = SPORTS[sport];
  if (cfg.overtimeStyle === 'extra') return String(period);
  return period > cfg.regulationPeriods ? 'OT' : `${cfg.periodPrefix}${period}`;
}

export function periodBadge(sport: SportId, period: number): string {
  return sport === 'mlb' ? `Inn ${period}` : formatPeriod(sport, period);
}

export function linescoreLabel(sport: SportId, i: number): string {
  const cfg = SPORTS[sport];
  if (cfg.overtimeStyle === 'extra') return String(i + 1);
  const reg = cfg.regulationPeriods;
  return i < reg ? `${i + 1}` : i === reg ? 'OT' : `OT${i - reg + 1}`;
}

export function isPickable(sport: SportId, seasonType?: number | null, isClubGame?: boolean | null): boolean {
  if (isClubGame === false) return false;
  return !(seasonType != null && SPORTS[sport].picksExcludedSeasonTypes.includes(seasonType));
}
