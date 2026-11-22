import { Fragment, useId } from 'react';
import type { LineupRow } from '../../api/nbaAnalytics';
import { formatValue } from '../analytics/axFormat';
import { PlayerLink } from '../PlayerLink';
import { lastName, sourceLine } from './nbaFormat';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsNba.css';

/** UI-SPEC Surface 4: the top five lineups by minutes. */
const MAX_LINEUPS = 5;

interface NbaLineupsProps {
  lineups: LineupRow[] | null | undefined;
  /** `Lineups with {Last name}` on player pages, `Lineups` on the team page. */
  title: string;
}

/**
 * Top five lineups with at least 20 minutes together (the server applies the floor). Renders nothing
 * at all when there are none: no heading and no placeholder (D-06).
 */
export function NbaLineups({ lineups, title }: NbaLineupsProps) {
  const titleId = useId();
  const rows = (lineups ?? []).filter((l) => l.players.length > 0).slice(0, MAX_LINEUPS);
  if (rows.length === 0) return null;

  return (
    <section className="ax-section axn-lineups" aria-labelledby={titleId}>
      <h2 className="ax-section__title" id={titleId}>
        {title}
      </h2>
      <p className="axn-section-source">{sourceLine('nba_stats')}</p>
      <div className="ax-table-wrap axn-lineups__wrap">
        <p className="ax-note ax-swipe">Swipe sideways to see all columns.</p>
        <table className="ax-table axn-lineups__table">
          <caption className="ax-sr-only">{title}</caption>
          <thead>
            <tr>
              <th scope="col">Lineup</th>
              <th scope="col">Minutes</th>
              <th scope="col">Net rating</th>
              <th scope="col">Off rating</th>
              <th scope="col">Def rating</th>
              <th scope="col" className="axn-lineups__ref">
                Team net
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((l) => {
              const full = l.players.map((p) => p.name).join(', ');
              return (
                <tr key={l.group_id}>
                  <th scope="row" className="axn-lineups__lineup">
                    <span className="axn-lineups__names" role="group" aria-label={`Lineup: ${full}`} title={full}>
                      {l.players.map((p, i) => (
                        <Fragment key={`${p.espn_id ?? p.name}-${i}`}>
                          {i > 0 ? ', ' : null}
                          <PlayerLink sport="nba" id={p.espn_id} name={lastName(p.name)} />
                        </Fragment>
                      ))}
                    </span>
                  </th>
                  <td>{formatValue(l.minutes, 'decimal1')}</td>
                  <td className="ax-td--value">{formatValue(l.net, 'net')}</td>
                  <td>{formatValue(l.off, 'rating')}</td>
                  <td>{formatValue(l.def, 'rating')}</td>
                  <td className="axn-lineups__ref">{formatValue(l.team_net, 'net')}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
