import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import type { TeamGame, TeamGames } from '../../api/client';
import { gamePath } from '../../config/sports';
import { useTeamGames } from '../../hooks/useTeamGames';
import { AxError } from '../analytics/AxStates';
import { TeamUpcoming } from '../analytics/TeamUpcoming';

const LOG_LIMIT = 5;

type Sport = 'nfl' | 'nba';

const dateLabel = (iso: string): string => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
};

const RESULT_WORD: Record<string, string> = { W: 'Win', L: 'Loss', T: 'Tie' };

function LogRow({ sport, game }: { sport: Sport; game: TeamGame }) {
  const hasScore = game.team_score != null && game.opponent_score != null;
  return (
    <li className="team-log__row">
      <Link to={gamePath(sport, game.game_id)} data-testid="team-log-link">
        <time dateTime={game.start_time}>{dateLabel(game.start_time)}</time>
        {' · '}
        {game.is_home ? 'vs' : '@'} {game.opponent_label}
        {game.result ? (
          <>
            {' · '}
            <span className="team-log__result" data-result={game.result}>
              <span className="ax-sr-only">{RESULT_WORD[game.result] ?? game.result} </span>
              <span aria-hidden="true">{game.result}</span>
            </span>
          </>
        ) : null}
        {hasScore ? ` ${game.team_score}–${game.opponent_score}` : ''}
      </Link>
    </li>
  );
}

/** Last five completed games. Owns its own pending, error and empty states. */
export function TeamGameLog({
  sport,
  games,
  isLoading,
  isError,
  onRetry,
}: {
  sport: Sport;
  games: TeamGames | undefined;
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
}) {
  if (!games) {
    if (isError) return <AxError message="Could not load game results." onRetry={onRetry} />;
    return <p className="ax-note" aria-busy={isLoading || undefined}>Loading game results</p>;
  }
  const rows = games.completed.slice(0, LOG_LIMIT);
  if (rows.length === 0) return <p className="ax-note">No completed games this season.</p>;
  return (
    <ul className="team-log" data-testid="team-log">
      {rows.map((g) => (
        <LogRow key={g.game_id} sport={sport} game={g} />
      ))}
    </ul>
  );
}

/**
 * Everyday sections in the agreed order after the header: upcoming schedule, roster, game log and a
 * collapsed analytics disclosure. Schedule and log use their own queries, so a slow or failed
 * analytics request never hides them. Upcoming is always the server's current season; the log
 * follows `logSeason` (the page's season: the URL season, else the analytics default season, else
 * null for the server's current season when analytics failed), sharing the current-season cache
 * entry when they match. While that season is still unknown (`logPending`) the log shows loading. Pages render this at one stable tree position in
 * both their loading and loaded states so the disclosure state survives analytics resolving.
 */
export function TeamGamesSections({
  sport,
  teamId,
  logSeason,
  logPending = false,
  roster,
  analytics,
  enabled = true,
}: {
  sport: Sport;
  teamId: string;
  logSeason: number | null;
  /** True while the page's season is still unknown (no URL season and analytics not resolved yet). */
  logPending?: boolean;
  roster: ReactNode;
  analytics: ReactNode;
  enabled?: boolean;
}) {
  const upcomingQ = useTeamGames(sport, teamId, null, enabled);
  const current = upcomingQ.data?.current_season ?? null;
  const sharesCurrent = logSeason == null || logSeason === current;
  const logQ = useTeamGames(sport, teamId, sharesCurrent ? null : logSeason, enabled && !logPending);
  // Only a response for this team (and the requested season) may be presented as current.
  const forTeam = (d: TeamGames | undefined) => (d && d.team.id === teamId ? d : undefined);
  const upcomingData = forTeam(upcomingQ.data);
  const logRaw = forTeam(logQ.data);
  const logData = logRaw && (logSeason == null || logRaw.season === logSeason) ? logRaw : undefined;
  const [open, setOpen] = useState(false);

  return (
    <>
      <section className="ax-section" aria-label="Upcoming games">
        <h2 className="ax-section__title">Upcoming games</h2>
        <TeamUpcoming
          sport={sport}
          games={upcomingData}
          isLoading={upcomingQ.isLoading}
          isError={upcomingQ.isError}
          onRetry={() => void upcomingQ.refetch()}
        />
      </section>
      <section className="ax-section" aria-label="Roster">
        <h2 className="ax-section__title">Roster</h2>
        {roster}
      </section>
      <section className="ax-section" aria-label="Recent results">
        <h2 className="ax-section__title">Recent results</h2>
        <TeamGameLog
          sport={sport}
          games={logPending ? undefined : logData}
          isLoading={logPending || logQ.isLoading || (logQ.isFetching && !logData)}
          isError={logQ.isError}
          onRetry={() => void logQ.refetch()}
        />
      </section>
      <details
        className="team-analytics"
        open={open}
        onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}
      >
        <summary className="team-analytics__summary">{open ? 'Hide analytics' : 'Show analytics'}</summary>
        {open ? analytics : null}
      </details>
    </>
  );
}

/** Identity header from the games response, shown while analytics (which owns the full header) loads. */
export function earlyTeamName(games: TeamGames | undefined, teamId: string): string | null {
  return games && games.team.id === teamId ? games.team.name : null;
}
