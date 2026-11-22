import type { GameDetailData } from '../../api/client';
import { periodBadge, type SportId } from '../../config/sports';
import { TeamLogo } from '../TeamLogo';
import { Linescore } from './Linescore';
import { MyPicksPanel } from './MyPicksPanel';
import { Leaders, StatCompare } from './PreviewTab';
import '../../styles/GameDetail.css';

export function RecapTab({ game, sport }: { game: GameDetailData; sport: SportId }) {
  const plays = game.scoringPlays ?? [];
  const teamByAbbr = (abbr?: string | null) =>
    [game.awayTeam, game.homeTeam].find((t) => t?.abbreviation && t.abbreviation === abbr);

  return (
    <>
      <Linescore game={game} sport={sport} />

      {plays.length > 0 && (
        <section className="gd-card">
          <h3 className="gd-card-title">Scoring summary</h3>
          <ul className="gd-plays">
            {plays.map((p, i) => {
              const t = teamByAbbr(p.team);
              return (
                <li key={i} className="gd-play is-scoring">
                  <span className="gd-play-time">
                    {p.period ? periodBadge(sport, p.period) : ''} {p.clock ?? ''}
                  </span>
                  <TeamLogo logo={t?.logo} logoDark={t?.logoDark} abbreviation={p.team} size={20} />
                  <span className="gd-play-text">{p.text}</span>
                  <span className="gd-play-score">
                    {p.awayScore ?? '-'}-{p.homeScore ?? '-'}
                  </span>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      <Leaders game={game} title="Top performers" sport={sport} />

      {game.teamStats && (
        <StatCompare
          away={game.teamStats.away ?? []}
          home={game.teamStats.home ?? []}
          awayAbbr={game.awayTeam?.abbreviation ?? 'Away'}
          homeAbbr={game.homeTeam?.abbreviation ?? 'Home'}
        />
      )}

      <MyPicksPanel gameId={game.id} />
    </>
  );
}
