import type { GameDetailData, InjuryEntry, LastFiveEntry, TeamStatEntry } from '../../api/client';
import type { SportId } from '../../config/sports';
import { useGameMatchups } from '../../hooks/useGameMatchups';
import { MyPicksPanel } from './MyPicksPanel';
import { OddsSection } from './OddsSection';
import { PlayerMatchups } from './PlayerMatchups';
import { TopPlayers } from './TopPlayers';
import { GameContextCards } from './GameContextCards';
import { PlayerLink } from '../PlayerLink';
import '../../styles/GameDetail.css';

function FormPills({ entries }: { entries: LastFiveEntry[] }) {
  if (!entries.length) return <div className="gd-muted">No recent games</div>;
  return (
    <div className="gd-form">
      {entries.map((e, i) => (
        <span
          key={i}
          className={`gd-form-pill ${e.result === 'W' ? 'is-win' : e.result === 'L' ? 'is-loss' : ''}`}
          title={`${e.result ?? ''} ${e.score ?? ''} ${e.atVs ?? ''} ${e.opponent ?? ''}`.trim()}
        >
          {e.result ?? '-'} {e.score ?? ''} {e.atVs ?? ''} {e.opponent ?? ''}
        </span>
      ))}
    </div>
  );
}

function Injuries({ list }: { list: InjuryEntry[] }) {
  if (!list.length) return <div className="gd-muted">None reported</div>;
  const badge = (s: string | null) => {
    const v = (s ?? '').toLowerCase();
    if (v.startsWith('out')) return 'O';
    if (v.startsWith('doubt')) return 'D';
    if (v.startsWith('quest')) return 'Q';
    return (s ?? '?').slice(0, 1).toUpperCase();
  };
  return (
    <ul className="gd-list">
      {list.slice(0, 6).map((p, i) => (
        <li key={`${p.name}-${i}`} className="gd-list-row">
          <span className={`gd-badge gd-badge-${badge(p.status).toLowerCase()}`} title={p.status ?? ''}>
            {badge(p.status)}
          </span>
          <span className="gd-list-main">{p.name ?? 'Unknown'}</span>
          <span className="gd-muted">{p.position ?? ''}</span>
        </li>
      ))}
    </ul>
  );
}

function StatCompare({ away, home, awayAbbr, homeAbbr }: { away: TeamStatEntry[]; home: TeamStatEntry[]; awayAbbr: string; homeAbbr: string }) {
  const rows = away
    .map((a, i) => ({ label: a.label, a: a.value, h: home.find((x) => x.label === a.label)?.value ?? home[i]?.value }))
    .filter((r) => r.label);
  if (!rows.length) return null;
  return (
    <section className="gd-card">
      <h3 className="gd-card-title">Team stats<span className="gd-card-sub">Per game</span></h3>
      <table className="gd-table">
        <thead>
          <tr>
            <th>{awayAbbr}</th>
            <th />
            <th>{homeAbbr}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.label}>
              <td>{r.a ?? '-'}</td>
              <td className="gd-stat-label">{r.label}</td>
              <td>{r.h ?? '-'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

export function Leaders({ game, title, sport }: { game: GameDetailData; title: string; sport: SportId }) {
  const leaders = game.leaders ?? [];
  if (!leaders.length) return null;
  const groups: [string, typeof leaders][] = [
    [game.awayTeam?.abbreviation ?? 'Away', leaders.filter((l) => l.team === game.awayTeam?.abbreviation)],
    [game.homeTeam?.abbreviation ?? 'Home', leaders.filter((l) => l.team === game.homeTeam?.abbreviation)],
  ];
  const shown = groups.some(([, l]) => l.length) ? groups : ([['', leaders]] as [string, typeof leaders][]);
  return (
    <section className="gd-card">
      <h3 className="gd-card-title">
        {title}
        {game.leadersLabel && <span className="gd-card-sub">{game.leadersLabel}</span>}
      </h3>
      <div className="gd-grid">
        {shown.map(([abbr, list]) => (
          <ul key={abbr} className="gd-list">
            {abbr && <li className="gd-list-head">{abbr}</li>}
            {list.map((l, i) => (
              <li key={i} className="gd-list-row">
                <span className="gd-muted gd-leader-cat">{l.category}</span>
                <span className="gd-list-main">
                  <PlayerLink sport={sport} id={l.athlete_id} name={l.player ?? ''} />
                </span>
                <span className="gd-leader-stat">{l.stat}</span>
              </li>
            ))}
          </ul>
        ))}
      </div>
    </section>
  );
}

export function PreviewTab({ game, sport }: { game: GameDetailData; sport: SportId }) {
  const matchups = useGameMatchups(sport, game.homeTeam?.id, game.awayTeam?.id);
  const awayAbbr = game.awayTeam?.abbreviation ?? 'Away';
  const homeAbbr = game.homeTeam?.abbreviation ?? 'Home';
  const series = game.seasonSeries;
  const injuriesAway = game.injuries?.away ?? [];
  const injuriesHome = game.injuries?.home ?? [];
  const hasMatchup =
    !!game.awayTeam?.record || !!game.homeTeam?.record || (game.lastFive?.away?.length ?? 0) > 0 || (game.lastFive?.home?.length ?? 0) > 0;
  const hasTopPlayers =
    (matchups.data?.home.top_players.length ?? 0) > 0 || (matchups.data?.away.top_players.length ?? 0) > 0;
  const start = game.startTime ? new Date(game.startTime) : null;

  return (
    <>
      {(hasMatchup || game.venue || start) && (
        <section className="gd-card">
          <h3 className="gd-card-title">
            Game info
            {(game.venue || start) && (
              <span className="gd-card-sub">
                {[game.venue, start && !Number.isNaN(start.getTime()) ? start.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : null]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
            )}
          </h3>
          {hasMatchup && (
            <div className="gd-grid">
              {(
                [
                  [awayAbbr, game.awayTeam?.record, game.lastFive?.away],
                  [homeAbbr, game.homeTeam?.record, game.lastFive?.home],
                ] as const
              ).map(([abbr, record, l5]) => (
                <div key={abbr}>
                  <div className="gd-list-head">
                    {abbr} {record && <span className="gd-muted">({record})</span>}
                  </div>
                  <FormPills entries={l5 ?? []} />
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      <GameContextCards game={game} sport={sport} />

      <MyPicksPanel gameId={game.id} compact />

      <TopPlayers data={matchups.data} loading={matchups.isLoading} sport={sport} awayAbbr={awayAbbr} homeAbbr={homeAbbr} />
      <PlayerMatchups data={matchups.data} sport={sport} awayAbbr={awayAbbr} homeAbbr={homeAbbr} />

      {(injuriesAway.length > 0 || injuriesHome.length > 0) && (
        <section className="gd-card">
          <h3 className="gd-card-title">Key injuries</h3>
          <div className="gd-grid">
            <div>
              <div className="gd-list-head">{awayAbbr}</div>
              <Injuries list={injuriesAway} />
            </div>
            <div>
              <div className="gd-list-head">{homeAbbr}</div>
              <Injuries list={injuriesHome} />
            </div>
          </div>
        </section>
      )}

      {series && series.events.length > 0 && (
        <section className="gd-card">
          <h3 className="gd-card-title">
            Head to head{series.summary && <span className="gd-card-sub">{series.summary}</span>}
          </h3>
          <ul className="gd-list">
            {series.events.map((e, i) => (
              <li key={e.id ?? i} className="gd-list-row">
                <span className="gd-muted">{e.date ? new Date(e.date).toLocaleDateString() : ''}</span>
                <span className="gd-list-main">
                  {e.away?.abbreviation} {e.away?.score ?? '-'} @ {e.home?.abbreviation} {e.home?.score ?? '-'}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {!hasTopPlayers && !matchups.isLoading && <Leaders game={game} title="Season leaders" sport={sport} />}

      {game.teamStats && <StatCompare away={game.teamStats.away ?? []} home={game.teamStats.home ?? []} awayAbbr={awayAbbr} homeAbbr={homeAbbr} />}

      <OddsSection game={game} sport={sport} />
    </>
  );
}

export { StatCompare };
