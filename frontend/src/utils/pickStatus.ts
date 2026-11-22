import type { Game } from '../api/client';
import type { Prediction } from '../hooks/usePredictionsQuery';
import { isGameLive } from './gameState';
import { formatAmerican } from './odds';

export type PickStatus = 'open' | 'live' | 'won' | 'lost' | 'refund' | 'void';

export const isSgpPick = (p: Prediction): boolean => p.prediction_type?.startsWith('sgp') ?? false;

export const isParlayPick = (p: Prediction): boolean => p.prediction_type === 'parlay';

/** True when a leg already lost but the parlay is still open on the server. */
export const parlayBusted = (p: Prediction): boolean => !!p.parlay_busted;

/** Single status source for My picks (list, cards, game-detail panel). */
export function pickStatus(p: Prediction, game?: Pick<Game, 'status' | 'startTime'> | null): PickStatus {
  if (isParlayPick(p)) {
    switch (p.parlay_status) {
      case 'won':
        return 'won';
      case 'lost':
        return 'lost';
      case 'refund':
        return 'refund';
      case 'void':
        return 'void';
      default:
        return p.parlay_legs?.some((l) => l.game_state === 'in') ? 'live' : 'open';
    }
  }
  if (isSgpPick(p)) {
    const r = p.sgp_result;
    if (r) {
      if (r.status === 'refund') return r.void_reason ? 'void' : 'refund';
      return r.profit > 0 ? 'won' : 'lost';
    }
  } else if (p.is_correct === true) return 'won';
  else if (p.is_correct === false) return 'lost';
  const legsLive = isSgpPick(p) && !!p.sgp_legs?.some((l) => l.live_value != null);
  return isGameLive(game) || legsLive ? 'live' : 'open';
}

export const isOpen = (s: PickStatus): boolean => s === 'open' || s === 'live';

const LABELS: Record<PickStatus, string> = {
  open: 'Pending',
  live: 'Live',
  won: 'Won',
  lost: 'Lost',
  refund: 'Refunded',
  void: 'Void',
};
export const statusLabel = (s: PickStatus): string => LABELS[s];

const TYPE_LABELS: Record<string, string> = { moneyline: 'Moneyline', spread: 'Spread', over_under: 'Total' };

/** Short label for a pick, e.g. "BOS Moneyline" or "Power parlay · 4 legs". */
export function pickLabel(p: Prediction): string {
  if (isParlayPick(p)) {
    const n = p.parlay_legs?.length ?? 0;
    return `Parlay · ${n} legs · ${formatAmerican(p.parlay_american)}`;
  }
  if (isSgpPick(p)) {
    const n = p.sgp_legs?.length;
    return n ? `${p.play_type === 'flex' ? 'Flex' : 'Power'} parlay · ${n} legs` : p.pick;
  }
  const t = TYPE_LABELS[p.prediction_type] ?? p.prediction_type;
  return `${p.pick} ${t}`;
}

/** Net profit/loss in pts for a settled pick (0 for refund/void/open). */
export function pickNet(p: Prediction, s: PickStatus): number {
  if (s === 'won' || s === 'lost') {
    if (isParlayPick(p)) return p.points_awarded ?? 0;
    if (isSgpPick(p) && p.sgp_result) return p.sgp_result.profit;
    if (s === 'won') return p.points_awarded ?? 0;
    return p.points_awarded < 0 ? p.points_awarded : -(p.wager_amount ?? 0);
  }
  return 0;
}

export function legProgress(p: Prediction): { hits: number; total: number } | null {
  const legs = p.sgp_legs;
  if (!legs || legs.length === 0) return null;
  return { hits: legs.filter((l) => l.leg_status === 'hit').length, total: legs.length };
}
export const isPlacedLive = (p: Prediction): boolean => !!p.placed_live;
