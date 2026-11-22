import { Link } from 'react-router-dom';
import type { TeamGame, TeamGames } from '../../api/client';
import { gamePath } from '../../config/sports';
import { AxError } from './AxStates';

const UPCOMING_LIMIT = 3;

const startLabel = (iso: string): string => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
};

function UpcomingRow({ sport, game }: { sport: 'nfl' | 'nba'; game: TeamGame }) {
  return (
    <li className="team-upcoming__row">
      <Link to={gamePath(sport, game.game_id)} data-testid="team-upcoming-link">
        <time dateTime={game.start_time}>{startLabel(game.start_time)}</time>
        {' · '}
        {game.is_home ? 'vs' : '@'} {game.opponent_label}
      </Link>
    </li>
  );
}

/** Next three games for a team. Owns its own loading, empty and unavailable states. */
export function TeamUpcoming({
  sport,
  games,
  isLoading,
  isError,
  onRetry,
}: {
  sport: 'nfl' | 'nba';
  games: TeamGames | undefined;
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
}) {
  if (isLoading && !games) return <p className="ax-note" aria-busy="true">Loading upcoming games</p>;
  if (isError && !games) return <AxError message="Could not load upcoming games." onRetry={onRetry} />;
  if (!games) return null;
  const next = games.upcoming.slice(0, UPCOMING_LIMIT);
  if (next.length === 0) {
    return (
      <p className="ax-note">
        {games.upcoming_status === 'ok' ? 'No upcoming games scheduled.' : 'The schedule is unavailable right now.'}
      </p>
    );
  }
  return (
    <>
      <ul className="team-upcoming" data-testid="team-upcoming">
        {next.map((g) => (
          <UpcomingRow key={g.game_id} sport={sport} game={g} />
        ))}
      </ul>
      {games.upcoming_status !== 'ok' ? <p className="ax-note">Some games may be missing from the schedule.</p> : null}
    </>
  );
}
