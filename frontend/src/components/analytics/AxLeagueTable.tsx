import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { TeamLogo } from '../TeamLogo';
import { ordinal } from './axFormat';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsHub.css';

export interface LeagueColumn {
  key: string;
  header: string;
  hidePhone?: boolean;
  align?: 'left' | 'right' | 'center';
}

export interface LeagueRow {
  id: string;
  rank: number | null;
  teamName: string;
  teamAbbr: string;
  logo?: string | null;
  logoDark?: string | null;
  href: string;
  cells: Record<string, ReactNode>;
  early_sample?: boolean;
}

interface AxLeagueTableProps {
  caption: string;
  columns: LeagueColumn[];
  rows: LeagueRow[];
  activeId?: string | null;
  onActive?: (id: string | null) => void;
  focalId?: string | null;
  /** Column key whose cell is bold on the focal row; defaults to 'net'. */
  focalKey?: string;
}

const isEmpty = (v: ReactNode) => v == null || v === '' || v === false;

export function AxLeagueTable({ caption, columns, rows, activeId, onActive, focalId, focalKey = 'net' }: AxLeagueTableProps) {
  return (
    <div className="ax-table-wrap">
      <table className="ax-table hub-table">
        <caption className="ax-sr-only">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Rank</th>
            <th scope="col">Team</th>
            {columns.map((c) => (
              <th key={c.key} scope="col" className={c.hidePhone ? 'ax-hide-phone' : undefined} style={c.align ? { textAlign: c.align } : undefined}>
                {c.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const focal = focalId != null ? r.id === focalId : r.rank === 1;
            const cls = [r.id === activeId ? 'is-highlighted' : '', focal ? 'is-focal' : ''].filter(Boolean).join(' ');
            return (
              <tr
                key={r.id}
                className={cls || undefined}
                onMouseEnter={() => onActive?.(r.id)}
                onMouseLeave={() => onActive?.(null)}
              >
                <td className="hub-rank">{r.rank ?? '—'}</td>
                <th scope="row">
                  <span className="hub-team">
                  <span className="hub-team__logo ax-hide-phone">
                    <TeamLogo logo={r.logo} logoDark={r.logoDark} abbreviation={r.teamAbbr} size={24} />
                  </span>
                  <Link
                    to={r.href}
                    onFocus={() => onActive?.(r.id)}
                    onBlur={() => onActive?.(null)}
                    style={focal ? { fontWeight: 700 } : undefined}
                  >
                    {r.teamName}
                  </Link>
                  {r.early_sample ? <span className="hub-early"> (early sample)</span> : null}
                  </span>
                </th>
                {columns.map((c) => (
                  <td
                    key={c.key}
                    className={c.hidePhone ? 'ax-hide-phone' : undefined}
                    style={{ ...(c.align ? { textAlign: c.align } : {}), ...(focal && c.key === focalKey ? { fontWeight: 700 } : {}) }}
                  >
                    {isEmpty(r.cells[c.key]) ? '—' : r.cells[c.key]}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export interface LeaderRow {
  id: string;
  rank: number | null;
  name: string;
  /** ESPN id; links to /players/nba/{id} when present. */
  playerId?: string | null;
  teamAbbr?: string | null;
  value: ReactNode;
}

interface LeaderTableProps {
  caption: string;
  statHeader: string;
  rows: LeaderRow[];
  rankOf: number;
  sport?: string;
}

export function LeaderTable({ caption, statHeader, rows, rankOf, sport = 'nba' }: LeaderTableProps) {
  return (
    <div className="ax-table-wrap">
      <table className="ax-table hub-table hub-leader-table">
        <caption className="ax-sr-only">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Player</th>
            <th scope="col" className="ax-hide-phone">Team</th>
            <th scope="col">{statHeader}</th>
            <th scope="col">Rank</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <th scope="row" className="hub-team">
                {r.playerId ? <Link to={`/players/${sport}/${r.playerId}`}>{r.name}</Link> : r.name}
              </th>
              <td className="ax-hide-phone">{r.teamAbbr || '—'}</td>
              <td>{isEmpty(r.value) ? '—' : r.value}</td>
              <td>{r.rank != null ? `${ordinal(r.rank)} of ${rankOf}` : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
