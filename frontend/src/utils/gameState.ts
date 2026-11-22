import type { Game } from '../api/client';

type GameLike = Pick<Game, 'status' | 'startTime'>;

/** In progress (display/ordering only: live dots, live-first, pickStatus 'live'). */
export function isGameLive(game: GameLike | null | undefined): boolean {
  return game?.status?.state === 'in';
}

/**
 * The one shared lock predicate. Locked when in progress, final, or start time has passed.
 * Unknown state with no parseable start time is NOT locked (fails open like the backend).
 */
export function isGameLocked(game: GameLike | null | undefined): boolean {
  if (!game) return false;
  const state = game.status?.state;
  if (state === 'in' || state === 'post') return true;
  if (game.startTime) {
    const t = new Date(game.startTime).getTime();
    if (!Number.isNaN(t) && Date.now() >= t) return true;
  }
  return false;
}
