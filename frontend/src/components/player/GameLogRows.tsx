import { useNavigate } from 'react-router-dom';
import type { PlayerGameLogRow, PlayerSport } from '../../api/client';
import { TeamLogo } from '../TeamLogo';
import { teamLogoUrl } from './PlayerHeader';
import { SPORTS, gamePath } from '../../config/sports';
import { GROUPED_SPORTS, NBA_LOG_COLS, fmtStat, madeAtt, type StatCol } from './playerStats';

function fmtDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

function nbaCell(row: PlayerGameLogRow, key: string): string {
  if (key === 'fg') return madeAtt(row, 'fgm', 'fga');
  if (key === 'fg3') return madeAtt(row, 'fg3m', 'fg3a');
  if (key === 'ft') return madeAtt(row, 'ftm', 'fta');
  const v = row[key];
  if (v == null) return '-';
  if (key === 'plus_minus' && typeof v === 'number' && v > 0) return `+${v}`;
  return String(v);
}

/** Columns for a set of game-log rows (NBA fixed, NFL only groups with data). */
export function logColumns(sport: PlayerSport, rows: PlayerGameLogRow[]): StatCol[] {
  const groups = GROUPED_SPORTS[sport];
  if (!groups) return NBA_LOG_COLS;
  return groups.flatMap((g) => g.cols).filter((c) => rows.some((r) => r[c.key] != null));
}

export function GameLogRows({
  sport,
  rows,
  cols,
}: {
  sport: PlayerSport;
  rows: PlayerGameLogRow[];
  cols: StatCol[];
}) {
  const navigate = useNavigate();
  const cellFor = (r: PlayerGameLogRow, c: StatCol) =>
    !GROUPED_SPORTS[sport]
      ? nbaCell(r, c.key)
      : r[c.key] == null
        ? '-'
        : c.key === 'pit_outs'
          ? fmtStat(r[c.key], c)
          : String(r[c.key]);
  const open = (id: string) => navigate(gamePath(sport, id));

  return (
    <div className="boxscore-scroll">
      <table className="boxscore-table player-table">
        <thead>
          <tr>
            <th className="boxscore-player-col">Date</th>
            <th>Opp</th>
            <th>Result</th>
            {cols.map((c) => (
              <th key={c.key}>{c.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr
              key={r.game_espn_id}
              className="player-row-link"
              tabIndex={0}
              onClick={() => open(r.game_espn_id)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') open(r.game_espn_id);
              }}
            >
              <td className="boxscore-player-col">
                {fmtDate(r.date)}
                {r.season_type === 1 && <span className="player-tag">{SPORTS[sport].preseasonLabel}</span>}
                {r.season_type === 3 && <span className="player-tag">Playoffs</span>}
              </td>
              <td className="player-opp">
                <span className="player-opp-inner">
                  <span className="player-ha">{r.home_away === 'away' ? '@' : 'vs'}</span>
                  {r.opponent_abbr && r.opponent_team_id && (
                    <TeamLogo logo={teamLogoUrl(sport, r.opponent_abbr)} abbreviation={r.opponent_abbr} size={18} />
                  )}
                  <span>{r.opponent_abbr ?? '-'}</span>
                </span>
              </td>
              <td className="player-result">
                {r.result ? <span className={`player-wl player-wl-${r.result}`}>{r.result}</span> : null}{' '}
                {r.team_score != null && r.opponent_score != null ? `${r.team_score}-${r.opponent_score}` : ''}
              </td>
              {r.did_not_play ? (
                <td colSpan={Math.max(cols.length, 1)} className="player-dnp">
                  DNP
                </td>
              ) : (
                cols.map((c) => <td key={c.key}>{cellFor(r, c)}</td>)
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
