import '../styles/Scoreboard.css';
import { useMemo } from 'react';
import type { SportSlate } from '../hooks/useSportOrder';
import type { Game } from '../api/client';
import type { ScoreContextEntry } from '../api/gameInsights';
import { SPORTS, type SportId } from '../config/sports';
import { GameCard } from './GameCard';
import { sortGamesForDisplay } from '../utils/gameOrder';
import axios from 'axios';

interface ScoreboardProps {
  sport: SportId;
  query: SportSlate;
  contextMap?: Record<string, ScoreContextEntry>;
  onGameSelect?: (gameId: string) => void;
}

interface Group {
  key: string;
  label: string;
  games: Game[];
}

const dayKey = (iso: string | null) => {
  const d = iso ? new Date(iso) : null;
  if (!d || Number.isNaN(d.getTime())) return 'tbd';
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
};

const dayLabel = (iso: string | null) => {
  const d = iso ? new Date(iso) : null;
  if (!d || Number.isNaN(d.getTime())) return 'Upcoming';
  const now = new Date();
  if (d.toDateString() === now.toDateString()) return 'Today';
  return d.toLocaleDateString([], { weekday: 'long', month: 'short', day: 'numeric' });
};

function groupGames(games: Game[], byDay: boolean): Group[] {
  const ordered = sortGamesForDisplay(games);
  const live = ordered.filter((g) => g.isLive);
  const rest = ordered.filter((g) => !g.isLive);
  const groups: Group[] = [];
  if (live.length) groups.push({ key: 'live', label: 'Live', games: live });
  if (!byDay) {
    if (rest.length) groups.push({ key: 'today', label: 'Today', games: rest });
    return groups;
  }
  // rest is already upcoming soonest-first, then finals newest-first; Map keeps that day order.
  const sorted = rest;
  const map = new Map<string, Group>();
  for (const g of sorted) {
    const k = dayKey(g.startTime);
    if (!map.has(k)) map.set(k, { key: k, label: dayLabel(g.startTime), games: [] });
    map.get(k)!.games.push(g);
  }
  return [...groups, ...map.values()];
}

export function Scoreboard({ sport, query, contextMap, onGameSelect }: ScoreboardProps) {
  const cfg = SPORTS[sport];
  const data = query.data;

  const groups = useMemo(
    () => (data ? groupGames(data.games, cfg.slate === 'week') : []),
    [data, cfg.slate],
  );

  const header = (
    <div className="scoreboard-header">
      <h2>{cfg.label} Scoreboard</h2>
      <span className={`sb-status ${query.streamHealthy ? 'live' : ''}`}>
        <span className="sb-status-dot" />
        {query.streamHealthy ? 'Live' : 'Updating every 30s'}
      </span>
    </div>
  );

  if (data === undefined) {
    if (query.isError) {
      return (
        <div className="scoreboard">
          {header}
          <div className="error" role="alert">
            {axios.isAxiosError(query.error) && query.error.response?.status === 503
              ? `Live ${cfg.label} scores are unavailable from our data provider right now.`
              : `Couldn't load ${cfg.label} games. The scores service may be waking up or unreachable.`}{' '}
            <button type="button" className="link-btn" onClick={() => query.refetch()} disabled={query.isFetching}>
              {query.isFetching ? 'Retrying…' : 'Try again'}
            </button>
          </div>
        </div>
      );
    }
    return (
      <div className="scoreboard">
        {header}
        <div className="games-grid games-list" aria-busy="true">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="gc-skeleton" />
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="scoreboard">
      {header}
      {data.games.length === 0 ? (
        <div className="no-games">
          <p className="no-games-title">No games scheduled</p>
          <p className="no-games-detail">There are no {cfg.label} games on the slate right now. Check back soon.</p>
        </div>
      ) : (
        groups.map((group) => (
          <section key={group.key} className="sb-group">
            <h3 className="sb-group-title">{group.label}</h3>
            <div className="games-grid games-list">
              {group.games.map((game) => (
                <GameCard
                  key={game.id}
                  game={game}
                  sport={sport}
                  context={contextMap?.[game.id]}
                  wide
                  onSelect={(id) => onGameSelect?.(id)}
                />
              ))}
            </div>
          </section>
        ))
      )}
    </div>
  );
}
