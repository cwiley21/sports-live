import { useState } from 'react';
import type { RosterGroup, RosterRow } from '../../api/nflAnalytics';
import type { PlayerSport } from '../../api/client';
import { PlayerLink } from '../PlayerLink';
import { AxChip } from './AxChip';
import { formatDelta, formatValue, sampleLine } from './axFormat';
import '../../styles/Analytics.css';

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

function Row({ row, sport, peer }: { row: RosterRow; sport: PlayerSport; peer: string }) {
  const hasValue = row.value != null;
  return (
    <li className="ax-roster__row">
      <Headshot row={row} />
      <span className="ax-roster__name">
        <PlayerLink sport={sport} id={row.espn_id} name={row.name} />
        {row.position ? <span className="ax-roster__pos">{row.position}</span> : null}
      </span>
      {hasValue ? (
        <span className="ax-roster__stat">
          <span className="ax-roster__value">{formatValue(row.value, row.format)}</span>
          {row.peer_avg != null ? (
            <AxChip delta={formatDelta((row.value as number) - row.peer_avg, row.format)} versus={`${peer} avg`} />
          ) : null}
          <span className="ax-roster__n">{sampleLine(row.n, row.n_unit)}</span>
        </span>
      ) : null}
    </li>
  );
}

function Group({ group, sport }: { group: RosterGroup; sport: PlayerSport }) {
  const [all, setAll] = useState(false);
  const rows = all ? group.rows : group.rows.slice(0, MAX_ROWS);
  if (group.rows.length === 0) return null;
  return (
    <div className="ax-roster__group">
      <h3 className="ax-label">{group.label}</h3>
      <ul className="ax-roster__list">
        {rows.map((r) => (
          <Row key={r.espn_id} row={r} sport={sport} peer={r.position ?? group.key} />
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

export function TeamRoster({ groups, sport }: { groups: RosterGroup[]; sport: PlayerSport }) {
  if (groups.every((g) => g.rows.length === 0)) return null;
  return (
    <div className="ax-roster">
      {groups.map((g) => (
        <Group key={g.key} group={g} sport={sport} />
      ))}
    </div>
  );
}
