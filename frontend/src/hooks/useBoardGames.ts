import { useMemo } from 'react';
import type { Game } from '../api/client';
import { isPickable, type SportId } from '../config/sports';
import { useSportOrder } from './useSportOrder';

export interface BoardSlate {
  sport: SportId;
  pending: boolean;
  games: Game[];
}

/**
 * Picks-board games: per-sport pickable, non-final slates (live games included), plus lookups.
 * `settled` is true only when every sport slate query has succeeded (none loading, none errored).
 * gameById covers every scoreboard game (including finals) so My picks can still show scores.
 */
export function useBoardGames() {
  const sections = useSportOrder();

  const slates = useMemo<BoardSlate[]>(
    () =>
      sections.map(({ sport, query, isLoading }) => ({
        sport,
        pending: isLoading,
        games: (query.data?.games ?? []).filter(
          (g) => g.status?.state !== 'post' && isPickable(sport, g.seasonType, g.isClubGame),
        ),
      })),
    [sections],
  );

  const gameById = useMemo(() => {
    const map = new Map<string, { sport: SportId; game: Game }>();
    sections.forEach(({ sport, query }) => query.data?.games?.forEach((g) => map.set(g.id, { sport, game: g })));
    return map;
  }, [sections]);

  const gameIds = useMemo(() => slates.flatMap((sl) => sl.games.map((g) => g.id)), [slates]);

  const settled = sections.every(({ query }) => query.isSuccess);

  return { sections, slates, gameById, gameIds, settled };
}
