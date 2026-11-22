import { useMemo } from 'react';
import { SPORT_ORDER, type SportId } from '../config/sports';
import { useScoreboard } from './useGamesQuery';
import { gamePhase, gameStartMs } from '../utils/gameOrder';

export type SportSlate = ReturnType<typeof useScoreboard>;

export interface OrderedSport {
  sport: SportId;
  query: SportSlate;
  isLoading: boolean;
}

/**
 * Off-season rule: a sport stays visible when it has a live game, OR a final game that started within
 * RECENT_FINAL_DAYS, OR a game scheduled within UPCOMING_DAYS.
 */
export const RECENT_FINAL_DAYS = 3;
export const UPCOMING_DAYS = 7;
const DAY_MS = 24 * 60 * 60 * 1000;

export interface SportOrderOptions {
  /** Hide off-season sports (Scores home). Default false: only sports with zero games are omitted. */
  hideOffSeason?: boolean;
}

const isToday = (iso?: string | null) => {
  if (!iso) return false;
  const d = new Date(iso);
  return !Number.isNaN(d.getTime()) && d.toDateString() === new Date().toDateString();
};

interface Row {
  idx: number;
  sport: SportId;
  loading: boolean;
  total: number;
  live: number;
  today: number;
  active: number;
  /** >0: latest past start (ms); <0: -(soonest future start); 0: none. */
  latest: number;
}

/** Higher = more recent. Past starts beat future starts; sooner future beats later future. */
const recency = (r: Row) => (r.latest >= 0 ? r.latest : -1e15 + r.latest);

/**
 * Runs the scoreboard hook for every registry sport (fixed-length list, so hook order is stable)
 * and returns them ordered: live > games today (more first) > any games. Sports with zero games
 * are omitted once loaded (and, with hideOffSeason, off-season sports too). Order only changes when
 * a sport's bucket changes, not on every tick.
 */
export function useSportOrder({ hideOffSeason = false }: SportOrderOptions = {}): OrderedSport[] {
  // SPORT_ORDER is a module constant: the hook count never changes between renders.
  const queries = SPORT_ORDER.map((sport) => useScoreboard(sport)); // eslint-disable-line react-hooks/rules-of-hooks

  const signature = SPORT_ORDER.map((sport, i) => {
    const q = queries[i];
    if (q.data === undefined) return `${sport}:loading`;
    const games = q.data.games ?? [];
    const live = games.some((g) => g.isLive);
    const today = games.filter((g) => isToday(g.startTime)).length;
    const now = Date.now();
    const active = games.some((g) => {
      const phase = gamePhase(g);
      if (phase === 'live') return true;
      const t = gameStartMs(g);
      if (!t) return false;
      if (phase === 'final') return t >= now - RECENT_FINAL_DAYS * DAY_MS;
      return t <= now + UPCOMING_DAYS * DAY_MS;
    });
    const starts = games.map(gameStartMs).filter((t) => t > 0);
    const past = starts.filter((t) => t <= now);
    const future = starts.filter((t) => t > now);
    const latest = past.length ? Math.max(...past) : future.length ? -Math.min(...future) : 0;
    return `${sport}:${games.length}:${live ? 1 : 0}:${today}:${active ? 1 : 0}:${latest}`;
  }).join('|');

  const order = useMemo(() => {
    const rows: Row[] = signature.split('|').map((part, idx) => {
      const [sport, a, b, c, d, e] = part.split(':');
      if (a === 'loading') {
        return { idx, sport: sport as SportId, loading: true, total: 0, live: 0, today: 0, active: 0, latest: 0 };
      }
      return {
        idx,
        sport: sport as SportId,
        loading: false,
        total: Number(a),
        live: Number(b),
        today: Number(c),
        active: Number(d),
        latest: Number(e),
      };
    });
    let keep = (r: Row) => r.loading || r.total > 0;
    if (hideOffSeason) {
      if (rows.some((r) => !r.loading && r.active)) {
        keep = (r) => r.loading || (r.total > 0 && r.active === 1);
      } else if (rows.every((r) => !r.loading)) {
        // Everything is off-season: fall back to the sport with the most recent game (never a blank page).
        const best = rows.filter((r) => r.total > 0).sort((x, y) => recency(y) - recency(x))[0];
        keep = (r) => r === best;
      }
    }
    const bucket = (r: Row) => (r.live ? 0 : r.today ? 1 : 2);
    return rows
      .filter(keep)
      .sort((x, y) => {
        if (x.loading || y.loading) return x.idx - y.idx;
        return bucket(x) - bucket(y) || (bucket(x) === 1 ? y.today - x.today : 0) || x.idx - y.idx;
      })
      .map((r) => r.idx);
  }, [signature, hideOffSeason]);

  return order.map((i) => ({
    sport: SPORT_ORDER[i],
    query: queries[i],
    isLoading: queries[i].data === undefined && !queries[i].isError,
  }));
}
