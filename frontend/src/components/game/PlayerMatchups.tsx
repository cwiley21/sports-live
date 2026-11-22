import type { GameMatchups, MatchupPlayer } from '../../api/client';
import type { SportId } from '../../config/sports';
import { PlayerLink } from '../PlayerLink';
import { fmtStat, keyLabel } from '../player/playerStats';
import { injuryBadge } from './TopPlayers';
import '../../styles/GameDetail.css';

function Side({ p, sport, oppAbbr, align }: { p: MatchupPlayer | null; sport: SportId; oppAbbr: string; align: 'left' | 'right' }) {
  if (!p) return <div className={`gd-mu-side gd-mu-${align}`}><span className="gd-muted">-</span></div>;
  const badge = injuryBadge(p.injury_status);
  const rk = p.rank_key;
  const avg = rk ? p.season_avg[rk] ?? p.rank_value : p.rank_value;
  const vsAvg = rk ? p.vs_opp.avg[rk] : null;
  return (
    <div className={`gd-mu-side gd-mu-${align}`}>
      <div className="gd-mu-name">
        <PlayerLink sport={sport} id={p.espn_id} name={p.name ?? 'Unknown'} />
        {badge && (
          <span className={`gd-badge gd-badge-${badge.cls}`} title={p.injury_status ?? ''}>
            {badge.letter}
          </span>
        )}
      </div>
      <div className="gd-mu-stat">
        {fmtStat(avg)} {rk ? keyLabel(rk) : ''} <span className="gd-muted">avg</span>
      </div>
      <div className="gd-muted gd-mu-vs">
        {p.vs_opp.games > 0
          ? `vs ${oppAbbr}: ${fmtStat(vsAvg)} in ${p.vs_opp.games} game${p.vs_opp.games === 1 ? '' : 's'}`
          : `vs ${oppAbbr}: no history`}
      </div>
    </div>
  );
}

export function PlayerMatchups({
  data,
  sport,
  awayAbbr,
  homeAbbr,
}: {
  data?: GameMatchups;
  sport: SportId;
  awayAbbr: string;
  homeAbbr: string;
}) {
  const rows = data?.matchups ?? [];
  if (!rows.length) return null;
  return (
    <section className="gd-card">
      <h3 className="gd-card-title">
        Player matchups<span className="gd-card-sub">{awayAbbr} @ {homeAbbr}</span>
      </h3>
      <ul className="gd-list">
        {rows.map((m, i) => (
          <li key={i} className="gd-matchup-row">
            <Side p={m.away} sport={sport} oppAbbr={homeAbbr} align="left" />
            <span className="gd-mu-pos">{m.away?.position ?? m.home?.position ?? ''}</span>
            <Side p={m.home} sport={sport} oppAbbr={awayAbbr} align="right" />
          </li>
        ))}
      </ul>
    </section>
  );
}
