import { useMemo } from 'react';
import type { Game, PlayerProp } from '../../api/client';
import type { BoardSlate } from '../../hooks/useBoardGames';
import { SPORT_ORDER, SPORTS, type SportId } from '../../config/sports';
import { useAllProps } from '../../hooks/useOddsQuery';
import { isGameLive, isGameLocked } from '../../utils/gameState';
import { orderGames } from './GameRail';
import { PropRow } from './PropRow';

interface TopPicksProps {
  slates: BoardSlate[];
  onTap: (prop: PlayerProp, pick: 'more' | 'less') => void;
}

const HEADLINE_STATS: Record<SportId, string[]> = {
  nba: ['player_points', 'player_points_rebounds_assists'],
  nfl: ['player_pass_yds', 'player_rush_yds', 'player_reception_yds'],
  mlb: ['batter_hits', 'pitcher_strikeouts'],
};

/** Per team: top 2 players by line on a headline stat (ties by name); cap 3 per game. */
function featuredFor(props: PlayerProp[]): PlayerProp[] {
  const bestPerPlayer = new Map<string, PlayerProp>();
  props.forEach((p) => {
    const cur = bestPerPlayer.get(p.player_name);
    if (!cur || p.line > cur.line) bestPerPlayer.set(p.player_name, p);
  });
  const byTeam = new Map<string, PlayerProp[]>();
  bestPerPlayer.forEach((p) => {
    const list = byTeam.get(p.team) ?? [];
    list.push(p);
    byTeam.set(p.team, list);
  });
  const cmp = (a: PlayerProp, b: PlayerProp) => b.line - a.line || a.player_name.localeCompare(b.player_name);
  const picked = Array.from(byTeam.values()).flatMap((list) => list.sort(cmp).slice(0, 2));
  return picked.sort(cmp).slice(0, 3);
}

export function TopPicks({ slates, onTap }: TopPicksProps) {
  // Fixed-length list over the module constant SPORT_ORDER: hook order is stable.
  const queries = SPORT_ORDER.map((sport) => useAllProps(sport)); // eslint-disable-line react-hooks/rules-of-hooks
  const dataSig = queries.map((q) => q.dataUpdatedAt).join('|');

  const cards = useMemo(() => {
    const out: { sport: SportId; game: Game; rows: PlayerProp[] }[] = [];
    SPORT_ORDER.forEach((sport, i) => {
      const slate = slates.find((sl) => sl.sport === sport);
      if (!slate) return;
      const all = queries[i].data ?? [];
      const headline = HEADLINE_STATS[sport];
      orderGames(slate.games).forEach((game) => {
        const rows = featuredFor(
          all.filter(
            (p) =>
              String(p.game_id) === game.id &&
              p.line > 0 &&
              p.sgp_supported !== false &&
              headline.includes(p.stat_type),
          ),
        );
        if (rows.length) out.push({ sport, game, rows });
      });
    });
    const start = (g: Game) => (g.startTime ? new Date(g.startTime).getTime() || Infinity : Infinity);
    return out.sort(
      (a, b) => Number(isGameLive(b.game)) - Number(isGameLive(a.game)) || start(a.game) - start(b.game),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slates, dataSig]);

  if (cards.length === 0) {
    return (
      <div className="empty-state">
        <p>No featured props yet. Pick a game above to browse its props.</p>
      </div>
    );
  }

  return (
    <div className="top-picks">
      {cards.map(({ sport, game, rows }) => {
        const locked = isGameLocked(game);
        return (
          <div key={game.id} className={`top-card${locked ? ' is-locked' : ''}`}>
            <h3 className="top-card-title">
              {isGameLive(game) && <span className="live-dot" />}
              <span className="badge info">{SPORTS[sport].label}</span>
              {game.awayTeam?.abbreviation ?? '?'} @ {game.homeTeam?.abbreviation ?? '?'}
            </h3>
            {rows.map((prop) => (
              <PropRow key={prop.id} sport={sport} prop={prop} disabled={locked} onTap={onTap} />
            ))}
          </div>
        );
      })}
    </div>
  );
}
