import type { SingleItem, SlipLeg } from '../store/slipStore';

export interface PreflightInput {
  singles: Pick<SingleItem, 'gameId' | 'stake' | 'placement'>[];
  parlayLegs: Pick<SlipLeg, 'propId'>[];
  parlayGameId?: string | null;
  parlayStake: number | null;
  balance: number | undefined;
  /** game ids for which isGameLocked is true (computed by the caller) */
  lockedGameIds: Set<string>;
  /** game-parlay mode; omitted = singles behaviour */
  mode?: 'singles' | 'parlay';
  lineStake?: number | null;
  /** first ineligible-leg / leg-count reason from parlayBlockReason */
  singlesBlockReason?: string | null;
}

export function slipPreflight(input: PreflightInput): { ok: boolean; reason: string | null } {
  const { singles, parlayLegs, parlayGameId, parlayStake, balance, lockedGameIds } = input;
  const hasParlay = parlayLegs.length > 0;
  const fail = (reason: string) => ({ ok: false, reason });

  if (typeof balance === 'number' && balance <= 0) {
    return fail("Betting Points balance is 0 - picks are blocked until next week's allotment.");
  }

  if (input.mode === 'parlay') {
    // Each Place sends exactly one request, so the prop SGP must be placed (or cleared) first.
    if (hasParlay) return fail('Place the parlay or the prop slip first');
    if (input.singlesBlockReason) return fail(input.singlesBlockReason);
    const lineStake = input.lineStake;
    if (lineStake == null || lineStake <= 0) return fail('Enter a stake');
    if (typeof balance === 'number' && lineStake > balance) return fail('Stake is more than your balance');
    if (singles.some((s) => s.placement !== 'live' && lockedGameIds.has(s.gameId))) return fail('Pregame line closed: remove it, then add the live line.');
    return { ok: true, reason: null };
  }

  if (hasParlay && parlayLegs.length < 2) return fail('Add at least 2 legs to the parlay');
  if (singles.some((s) => s.stake == null || s.stake <= 0) || (hasParlay && (parlayStake == null || parlayStake <= 0))) {
    return fail('Enter a stake');
  }
  const total =
    singles.reduce((sum, s) => sum + (s.stake ?? 0), 0) + (hasParlay ? (parlayStake ?? 0) : 0);
  if (typeof balance === 'number' && total > balance) return fail('Stake is more than your balance');
  if (singles.some((s) => s.placement !== 'live' && lockedGameIds.has(s.gameId))) {
    return fail('Pregame line closed: remove it, then add the live line.');
  }
  if (hasParlay && parlayGameId && lockedGameIds.has(parlayGameId)) {
    return fail('A game has started: remove it');
  }
  return { ok: true, reason: null };
}
