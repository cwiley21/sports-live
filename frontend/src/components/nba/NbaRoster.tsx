import { useState } from 'react';
import type { RosterGroup, RosterRow } from '../../api/nbaAnalytics';
import { PlayerLink } from '../PlayerLink';
import { AxChip } from '../analytics/AxChip';
import { formatDelta, formatValue } from '../analytics/axFormat';
import { cohortWord, nbaSampleLine } from './nbaFormat';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsNba.css';

const MAX_ROWS = 8;

const initials = (name: string) =>
  name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase();

function Headshot({ row }: { row: RosterRow }) {
  const [failed, setFailed] = useState(false);
  if (row.headshot && !failed) {
    return (
      <img className="ax-roster__shot" src={row.headshot} alt="" width={24} height={24} loading="lazy" onError={() => setFailed(true)} />
    );
  }
  return (
    <span className="ax-roster__shot ax-roster__shot--fallback" aria-hidden="true">
      {initials(row.name)}
    </span>
  );
}

function Row({ row, peer }: { row: RosterRow; peer: string }) {
  const hasValue = row.value != null;
  const sample = nbaSampleLine(row.n, row.n_unit);
  return (
    <li className="ax-roster__row axn-roster__row">
      <Headshot row={row} />
      <span className="ax-roster__name">
        <PlayerLink sport="nba" id={row.espn_id} name={row.name} />
        {row.position ? <span className="ax-roster__pos">{row.position}</span> : null}
      </span>
      {hasValue ? (
        <span className="ax-roster__stat">
          <span className="ax-roster__value" title="True shooting %">
            <span className="ax-sr-only">True shooting % </span>
            {formatValue(row.value, row.format)}
          </span>
          {row.peer_avg != null ? (
            <AxChip delta={formatDelta((row.value as number) - row.peer_avg, row.format)} versus={`${peer} avg`} />
          ) : null}
          {sample ? <span className="ax-roster__n">{sample}</span> : null}
        </span>
      ) : null}
    </li>
  );
}

function Group({ group }: { group: RosterGroup }) {
  const [all, setAll] = useState(false);
  if (group.rows.length === 0) return null;
  const rows = all ? group.rows : group.rows.slice(0, MAX_ROWS);
  // "Guards" -> "guard" for the chip (`+2.1% vs guard avg`).
  const peer = cohortWord(group.label.replace(/s$/i, ''));
  return (
    <div className="ax-roster__group">
      <h3 className="ax-label">{group.label}</h3>
      <ul className="ax-roster__list">
        {rows.map((r) => (
          <Row key={r.espn_id} row={r} peer={peer} />
        ))}
      </ul>
      {group.rows.length > MAX_ROWS ? (
        <button type="button" className="ax-roster__more" onClick={() => setAll((v) => !v)}>
          {all ? 'Show fewer' : `Show all ${group.rows.length}`}
        </button>
      ) : null}
    </div>
  );
}

/**
 * Guards, Forwards and Centers with the true shooting % headline and a same-position reference.
 * Same markup as the NFL TeamRoster, which is typed to the NFL row shape and cannot be reused.
 */
export function NbaRoster({ groups }: { groups: RosterGroup[] }) {
  if (groups.every((g) => g.rows.length === 0)) return null;
  const source = groups.find((g) => g.rows.length > 0)?.source_text;
  return (
    <div className="ax-roster axn-roster">
      {source ? <p className="axn-section-source">{source}</p> : null}
      {groups.map((g) => (
        <Group key={g.key} group={g} />
      ))}
    </div>
  );
}
