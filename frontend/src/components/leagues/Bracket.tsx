import type { BracketMatchup, BracketResponse } from '../../api/standings';
import { TeamLogo } from '../TeamLogo';

function Matchup({ m }: { m: BracketMatchup }) {
  return (
    <li className="lg-card">
      {m.teams.map((t) => (
        <div key={t.team_id} className={t.winner ? 'lg-card__row is-winner' : 'lg-card__row'}>
          <span className="lg-card__seed">{t.seed ?? ''}</span>
          <TeamLogo logo={t.logo} abbreviation={t.abbreviation} size={24} />
          <span className="lg-card__abbr">
            {t.abbreviation}
            {t.winner && <span className="ax-sr-only"> (winner)</span>}
          </span>
          <span className="lg-card__score">{t.score ?? ''}</span>
        </div>
      ))}
      {m.status_text && <p className="lg-card__status">{m.status_text}</p>}
    </li>
  );
}

function Champion({ data }: { data: BracketResponse }) {
  if (!data.champion_team_id) return null;
  const team = data.rounds
    .flatMap((r) => r.groups.flatMap((g) => g.matchups.flatMap((m) => m.teams)))
    .find((t) => t.team_id === data.champion_team_id);
  if (!team) return null;
  return (
    <section className="lg-round lg-round--champ" aria-label="Champion">
      <div className="lg-card lg-card--champ">
        <div className="lg-card__row is-winner">
          <TeamLogo logo={team.logo} abbreviation={team.abbreviation} size={36} />
          <span className="lg-card__abbr">{team.abbreviation}</span>
        </div>
        <p className="lg-card__status">Champion</p>
      </div>
    </section>
  );
}

/** Rounds as columns on desktop, a vertical list on phones (CSS only). */
export function Bracket({ data }: { data: BracketResponse }) {
  const rounds = [...data.rounds].sort((a, b) => a.order - b.order);
  return (
    <div className="lg-bracket">
      {data.play_in.length > 0 && (
        <section className="lg-round lg-round--playin">
          <h3 className="lg-h2">Play-in</h3>
          <ul className="lg-list">
            {data.play_in.map((m) => (
              <Matchup key={m.id} m={m} />
            ))}
          </ul>
        </section>
      )}
      {rounds.map((round) => (
        <section key={round.order} className="lg-round">
          <h3 className="lg-h2">{round.name}</h3>
          {round.groups.map((g, i) => (
            <div key={g.label ?? i} className="lg-group-block">
              {g.label && <p className="lg-grouplabel">{g.label}</p>}
              <ul className="lg-list">
                {g.matchups.map((m) => (
                  <Matchup key={m.id} m={m} />
                ))}
              </ul>
            </div>
          ))}
        </section>
      ))}
      <Champion data={data} />
    </div>
  );
}
