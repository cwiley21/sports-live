import type { CSSProperties } from 'react';
import type { GameDetailData, Team } from '../../api/client';
import { TeamLogo, useDataTheme } from '../TeamLogo';
import { SPORTS, periodBadge, type SportId } from '../../config/sports';
import { pickAccent } from '../../utils/teamColor';
import { TeamLink } from '../TeamLink';
import '../../styles/GameDetail.css';

function statusLine(game: GameDetailData, sport: SportId): string {
  const s = game.status;
  if (s?.state === 'in') return s.detail || (s.period ? `${periodBadge(sport, s.period)} ${s.clock ?? ''}`.trim() : 'Live');
  if (s?.state === 'post') return s.detail || 'Final';
  if (game.startTime) {
    const d = new Date(game.startTime);
    if (!Number.isNaN(d.getTime())) {
      return d.toLocaleString(undefined, {
        weekday: 'short',
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
      });
    }
  }
  return s?.detail || '';
}

function Side({
  team,
  side,
  possession,
  showScore,
  sport,
}: {
  sport: SportId;
  team: Team | null;
  side: 'away' | 'home';
  possession: boolean;
  showScore: boolean;
}) {
  const theme = useDataTheme();
  const accent = pickAccent(team?.color, team?.alternateColor, theme);
  const style = { '--team-accent': accent } as CSSProperties;
  return (
    <div className={`gd-side gd-side-${side}`} style={style}>
      <TeamLogo logo={team?.logo} logoDark={team?.logoDark} abbreviation={team?.abbreviation} size={56} />
      <div className="gd-side-meta">
        <div className="gd-team-name">
          {possession && <span className="gd-poss" title="Possession" aria-label="Possession" />}
          {(sport === 'nfl' || sport === 'nba') && team?.id ? (
            <TeamLink teamId={team.id} sport={sport} name={team.displayName || team.name || team.abbreviation || 'TBD'} />
          ) : (
            team?.displayName || team?.name || team?.abbreviation || 'TBD'
          )}
        </div>
        {team?.record && <div className="gd-record">{team.record}</div>}
      </div>
      <div className="gd-score">{showScore ? (team?.score ?? 0) : ''}</div>
    </div>
  );
}

export function TeamHeader({ game, hasSituation, sport }: { game: GameDetailData; hasSituation: boolean; sport: SportId }) {
  const state = game.status?.state;
  const poss = hasSituation && state === 'in' ? game.situation?.possession : null;
  const showScore = state !== 'pre';
  return (
    <header className="gd-header">
      <Side sport={sport} team={game.awayTeam} side="away" possession={!!poss && poss === game.awayTeam?.id} showScore={showScore} />
      <div className="gd-status">
        <div className={`gd-status-line ${state === 'in' ? 'is-live' : ''}`}>{statusLine(game, sport)}</div>
        {sport === 'mlb' && game.seasonType === 1 && <span className="gd-pill">{SPORTS[sport].preseasonLabel}</span>}
        {game.venue && <div className="gd-venue">{game.venue}</div>}
      </div>
      <Side sport={sport} team={game.homeTeam} side="home" possession={!!poss && poss === game.homeTeam?.id} showScore={showScore} />
    </header>
  );
}
