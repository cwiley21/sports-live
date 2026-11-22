import type { Game } from '../api/client';

export type GamePhase = 'live' | 'final' | 'upcoming';

/** Start time in ms, or 0 when missing/unparseable. */
export function gameStartMs(g: Pick<Game, 'startTime'>): number {
  const t = g.startTime ? new Date(g.startTime).getTime() : NaN;
  return Number.isNaN(t) ? 0 : t;
}

export function gamePhase(g: Pick<Game, 'isLive' | 'status'>): GamePhase {
  if (g.isLive || g.status?.state === 'in') return 'live';
  if (g.status?.state === 'post') return 'final';
  return 'upcoming';
}

const PHASE_RANK: Record<GamePhase, number> = { live: 0, upcoming: 1, final: 2 };

/**
 * Display order: LIVE first, then UPCOMING soonest-first, then FINAL newest-first.
 * Returns a new array; the input (query data) is never mutated.
 */
export function sortGamesForDisplay(games: Game[]): Game[] {
  return [...games].sort((a, b) => {
    const pa = gamePhase(a);
    const pb = gamePhase(b);
    if (pa !== pb) return PHASE_RANK[pa] - PHASE_RANK[pb];
    if (pa === 'final') return gameStartMs(b) - gameStartMs(a);
    return gameStartMs(a) - gameStartMs(b);
  });
}
