import type { Game } from '../../api/client';
import type { BoardSlate } from '../../hooks/useBoardGames';
import { SPORTS } from '../../config/sports';
import { isGameLive, isGameLocked } from '../../utils/gameState';

interface GameRailProps {
  slates: BoardSlate[];
  selectedGameId: string | null;
  onSelect: (gameId: string | null) => void;
}

const startMs = (g: Game) => {
  const t = g.startTime ? new Date(g.startTime).getTime() : NaN;
  return Number.isNaN(t) ? Infinity : t;
};

/** Live games first, then soonest start. */
export const orderGames = (games: Game[]): Game[] =>
  [...games].sort((a, b) => Number(isGameLive(b)) - Number(isGameLive(a)) || startMs(a) - startMs(b));

const startLabel = (g: Game) => {
  if (!g.startTime) return '';
  const d = new Date(g.startTime);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
};

export function GameRail({ slates, selectedGameId, onSelect }: GameRailProps) {
  return (
    <div className="game-rail" role="group" aria-label="Games">
      <button
        type="button"
        className={`rail-chip${selectedGameId === null ? ' active' : ''}`}
        aria-pressed={selectedGameId === null}
        onClick={() => onSelect(null)}
      >
        Top picks
      </button>
      {slates
        .filter((sl) => sl.games.length > 0)
        .map((sl) => (
          <div key={sl.sport} className="rail-group">
            <span className="rail-sport-tag">{SPORTS[sl.sport].label}</span>
            {orderGames(sl.games).map((game) => {
              const live = isGameLive(game);
              const locked = isGameLocked(game);
              const label = `${game.awayTeam?.abbreviation ?? '?'} @ ${game.homeTeam?.abbreviation ?? '?'}`;
              return (
                <button
                  key={game.id}
                  type="button"
                  className={`rail-chip${selectedGameId === game.id ? ' active' : ''}${locked ? ' is-locked' : ''}`}
                  aria-pressed={selectedGameId === game.id}
                  onClick={() => onSelect(game.id)}
                >
                  {live && <span className="live-dot" />}
                  {label}
                  {!live && <span className="rail-time">{startLabel(game)}</span>}
                </button>
              );
            })}
          </div>
        ))}
    </div>
  );
}
