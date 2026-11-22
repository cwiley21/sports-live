import type { SingleItem } from '../store/slipStore';

// Must match SAME_GAME_HAIRCUT in src/core/parlay.py (server is the source of truth).
export const SAME_GAME_HAIRCUT = 0.2;
export const MIN_PARLAY_LEGS = 2;
export const MAX_PARLAY_LEGS = 10;

export interface MovedLeg {
  sport: string;
  game_id: string;
  market: string;
  pick: string;
  old_line: number | null;
  old_odds: number | null;
  new_line: number | null;
  new_odds: number | null;
  new_provider?: string | null;
  new_fetched_at?: string | null;
}

export function americanToDecimal(odds: number): number {
  return odds > 0 ? 1 + odds / 100 : 1 + 100 / Math.abs(odds);
}

export function decimalToAmerican(d: number): number {
  if (d >= 2) return Math.round((d - 1) * 100);
  return Math.round(-100 / (d - 1));
}

export interface ParlayPricing {
  decimal: number | null;
  american: number | null;
  profit: number | null;
  returns: number | null;
}

type PricedItem = Pick<SingleItem, 'sport' | 'gameId' | 'oddsAtPick'>;

/** Client-side preview of the server price: product of decimals x (1 - haircut)^E. */
export function parlayPricing(items: PricedItem[], stake: number | null): ParlayPricing {
  const empty: ParlayPricing = { decimal: null, american: null, profit: null, returns: null };
  if (items.length < MIN_PARLAY_LEGS) return empty;
  let base = 1;
  const perGame = new Map<string, number>();
  for (const it of items) {
    if (it.oddsAtPick == null || it.oddsAtPick === 0) return empty;
    base *= americanToDecimal(it.oddsAtPick);
    const key = `${it.sport}:${it.gameId}`;
    perGame.set(key, (perGame.get(key) ?? 0) + 1);
  }
  let extra = 0;
  for (const n of perGame.values()) extra += Math.max(0, n - 1);
  const decimal = Math.round(base * (1 - SAME_GAME_HAIRCUT) ** extra * 1e6) / 1e6;
  const american = decimal > 1 ? decimalToAmerican(decimal) : null;
  if (stake == null || stake <= 0) return { decimal, american, profit: null, returns: null };
  const profit = Math.round(stake * (decimal - 1));
  return { decimal, american, profit, returns: stake + profit };
}

/** Reason per single id; null = eligible. */
export function parlayEligibility(
  items: SingleItem[],
  lockedGameIds: Set<string>,
): Map<string, string | null> {
  const out = new Map<string, string | null>();
  const seen = new Set<string>();
  for (const it of items) {
    let reason: string | null = null;
    const live = it.placement === 'live';
    if (!live && lockedGameIds.has(it.gameId)) {
      reason = 'Pregame line closed: remove it, then add the live line.';
    } else if (live && it.oddsAtPick == null) {
      reason = 'Live odds unavailable: remove it to continue';
    } else {
      const key = `${it.sport}:${it.gameId}:${it.market}`;
      if (seen.has(key)) reason = 'Duplicate market in this game';
      else if (it.oddsAtPick == null) reason = 'Odds unavailable';
      seen.add(key);
    }
    out.set(it.id, reason);
  }
  return out;
}

/** Append the remove hint unless the reason already carries one. */
export function withRemoveHint(reason: string): string {
  return reason.includes('remove it') ? reason : `${reason}: remove it to continue`;
}

export function eligibleLineSingles(items: SingleItem[], lockedGameIds: Set<string>): SingleItem[] {
  const elig = parlayEligibility(items, lockedGameIds);
  return items.filter((i) => elig.get(i.id) === null);
}

/** Why Place is blocked in parlay mode, or null when the leg set is valid. */
export function parlayBlockReason(items: SingleItem[], lockedGameIds: Set<string>): string | null {
  if (items.length < MIN_PARLAY_LEGS) return 'Add at least 2 picks';
  if (items.length > MAX_PARLAY_LEGS) return 'Max 10 legs';
  const elig = parlayEligibility(items, lockedGameIds);
  for (const it of items) {
    const r = elig.get(it.id);
    if (r) return r;
  }
  return null;
}
