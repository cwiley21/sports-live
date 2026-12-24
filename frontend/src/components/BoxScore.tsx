import { useState } from 'react';
import '../styles/BoxScore.css';
import type { SportId } from '../config/sports';
import { PlayerLink } from './PlayerLink';
import type { BoxCategory, BoxScoreResponse, BoxScoreTeam } from '../hooks/useBoxScoreQuery';

function CategoryTable({ cat, sport }: { cat: BoxCategory; sport: SportId }) {
  const labels = cat.labels ?? [];
  const hasTotals = cat.totals && Object.keys(cat.totals).length > 0;
  return (
    <div className="boxscore-group">
      <div className="boxscore-group-title">{cat.title || cat.name || 'Stats'}</div>
      <div className="boxscore-scroll">
        <table className="boxscore-table">
          <thead>
            <tr>
              <th className="boxscore-player-col">Player</th>
              {labels.map((l, li) => (
                <th key={`${l}-${li}`}>{l}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {cat.athletes.map((a, i) => (
              <tr key={`${a.name}-${i}`}>
                <td className="boxscore-player-col">
                  <PlayerLink sport={sport} id={a.id} name={a.name ?? 'Unknown'} />
                  {a.position ? <span className="boxscore-pos">{a.position}</span> : null}
                </td>
                {labels.map((l, li) => (
                  <td key={`${l}-${li}`}>{a.stats?.[l] ?? '-'}</td>
                ))}
              </tr>
            ))}
            {hasTotals && (
              <tr className="boxscore-totals">
                <td className="boxscore-player-col">Totals</td>
                {labels.map((l, li) => (
                  <td key={`${l}-${li}`}>{cat.totals[l] ?? ''}</td>
                ))}
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function TeamBox({ team, sport }: { team: BoxScoreTeam; sport: SportId }) {
  return (
    <section className="boxscore-team">
      <h3 className="boxscore-team-name">{team.team ?? 'Team'}</h3>
      {team.categories.map((c, i) => (
        <CategoryTable key={`${c.name}-${i}`} cat={c} sport={sport} />
      ))}
    </section>
  );
}

interface BoxScoreProps {
  data?: BoxScoreResponse;
  isLoading: boolean;
  isError: boolean;
  sport?: SportId;
}

export function BoxScore({ data, isLoading, isError, sport = 'nfl' }: BoxScoreProps) {
  const [selected, setSelected] = useState<'away' | 'home'>('away');
  if (!data) {
    if (isLoading) return <div className="boxscore-empty">Loading box score...</div>;
    if (isError) return <div className="boxscore-empty">Could not load box score.</div>;
    return null;
  }
  const away = data.awayTeam ?? data.teams?.[0];
  const home = data.homeTeam ?? data.teams?.[1];
  const has = (t?: BoxScoreTeam) => !!t && (t.categories?.length ?? 0) > 0;
  const teams = [
    { key: 'away' as const, team: away },
    { key: 'home' as const, team: home },
  ].filter((x) => has(x.team));
  if (teams.length === 0) {
    return (
      <div className="boxscore-empty">
        {sport === 'nfl' ? 'Box score not yet available' : 'Box score available once the game starts.'}
      </div>
    );
  }
  const current = teams.find((t) => t.key === selected) ?? teams[0];
  return (
    <div className="boxscore-content">
      {teams.length > 1 && (
        <div className="boxscore-switch" role="tablist">
          {teams.map((t) => (
            <button
              key={t.key}
              role="tab"
              aria-selected={current.key === t.key}
              className={`boxscore-switch-btn ${current.key === t.key ? 'active' : ''}`}
              onClick={() => setSelected(t.key)}
            >
              {t.team!.team ?? t.key}
            </button>
          ))}
        </div>
      )}
      <TeamBox team={current.team!} sport={sport} />
    </div>
  );
}
