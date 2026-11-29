import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { playersAPI, type PlayerSearchHit } from '../api/client';
import type { PassRushResponse } from '../api/nflAnalytics';
import { usePlayerPassRush, useTeamPassRush } from './useNflSpatial';

export interface MatchupSideData {
  resp: PassRushResponse | undefined;
  /** True when `resp` is kept over from a different query key (another team, QB, side or season). */
  isPlaceholderData: boolean;
  isError: boolean;
  refetch: () => void;
}

interface Args {
  defenseId: string | null;
  offenseId: string | null;
  qbId: string | null;
  by: 'team' | 'qb';
  season: number | null;
}

const toSide = (q: {
  data: PassRushResponse | undefined;
  isPlaceholderData: boolean;
  isError: boolean;
  refetch: () => unknown;
}): MatchupSideData => ({
  resp: q.data,
  isPlaceholderData: q.isPlaceholderData,
  isError: q.isError,
  refetch: () => void q.refetch(),
});

/**
 * Per-side pass-rush queries for the Matchups tab. All hooks are always called; a query is
 * enabled only when its id is present. The offense side is a team or a QB, per `by`.
 */
export function useMatchupData({ defenseId, offenseId, qbId, by, season }: Args) {
  const defense = useTeamPassRush(defenseId ?? undefined, { season, side: 'defense' });
  const offenseTeam = useTeamPassRush(by === 'team' ? (offenseId ?? undefined) : undefined, {
    season,
    side: 'offense',
  });
  const offenseQb = usePlayerPassRush(by === 'qb' ? (qbId ?? undefined) : undefined, { season });
  return { defense: toSide(defense), offense: toSide(by === 'qb' ? offenseQb : offenseTeam) };
}

const DEBOUNCE_MS = 250;
const MIN_CHARS = 2;
/** GET /players/search has no position filter and caps limit at 50, so ask for the maximum before keeping QBs. */
export const QB_SEARCH_LIMIT = 50;
const FIVE_MIN = 5 * 60 * 1000;

/** Debounced NFL player search that keeps quarterbacks only. No request under 2 characters. */
export function useQbSearch(text: string) {
  const [debounced, setDebounced] = useState('');
  useEffect(() => {
    const t = setTimeout(() => setDebounced(text.trim()), DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [text]);
  const enabled = debounced.length >= MIN_CHARS;
  const q = useQuery({
    queryKey: ['players', 'search', 'nfl-qb', debounced],
    queryFn: async () => (await playersAPI.search(debounced, 'nfl', QB_SEARCH_LIMIT)).filter((h) => h.position_abbr === 'QB'),
    enabled,
    staleTime: FIVE_MIN,
    retry: false,
  });
  const results: PlayerSearchHit[] = enabled ? (q.data ?? []) : [];
  return { results, isFetching: q.isFetching || text.trim() !== debounced };
}
