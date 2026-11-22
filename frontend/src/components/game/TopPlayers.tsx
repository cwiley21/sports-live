import type { GameMatchups, MatchupPlayer } from '../../api/client';
import type { SportId } from '../../config/sports';
import { PlayerLink } from '../PlayerLink';
import { fmtStat, keyLabel } from '../player/playerStats';
import '../../styles/skeleton.css';
import '../../styles/GameDetail.css';

export function injuryBadge(status: string | null | undefined): { letter: string; cls: string } | null {
  const v = (status ?? '').trim().toLowerCase();
  if (!v || v === 'healthy' || v === 'active') return null;
  if (v.startsWith('out') || v.startsWith('ir') || v.startsWith('injured')) return { letter: 'O', cls: 'o' };
  if (v.startsWith('doubt')) return { letter: 'D', cls: 'd' };
  return { letter: 'Q', cls: 'q' };
}

function PlayerCard({ p, sport }: { p: MatchupPlayer; sport: SportId }) {
  const badge = injuryBadge(p.injury_status);
  return (
    <li className="gd-player-card">
      {p.headshot_url && <img className="gd-player-img" src={p.headshot_url} alt="" loading="lazy" />}
      <div className="gd-player-body">
        <div className="gd-player-head">
          <PlayerLink sport={sport} id={p.espn_id} name={p.name ?? 'Unknown'} />
          <span className="gd-muted">
            {p.position ?? ''}
            {p.jersey ? ` #${p.jersey}` : ''}
          </span>
          {badge && (
            <span className={`gd-badge gd-badge-${badge.cls}`} title={p.injury_status ?? ''}>
              {badge.letter}
            </span>
          )}
        </div>
        <div className="gd-chips">
          {Object.entries(p.season_avg).map(([k, v]) => (
            <span key={k} className="gd-stat-chip">
              <span className="gd-stat-chip-label">{keyLabel(k)}</span> {fmtStat(v)}
            </span>
          ))}
        </div>
      </div>
    </li>
  );
}

export function TopPlayers({
  data,
  loading,
  sport,
  awayAbbr,
  homeAbbr,
}: {
  data?: GameMatchups;
  loading: boolean;
  sport: SportId;
  awayAbbr: string;
  homeAbbr: string;
}) {
  if (loading && !data) {
    return (
      <section className="gd-card" aria-busy="true">
        <h3 className="gd-card-title">Top players</h3>
        <div className="skeleton-block gd-skel-block" />
      </section>
    );
  }
  const away = data?.away.top_players ?? [];
  const home = data?.home.top_players ?? [];
  if (!away.length && !home.length) return null;
  return (
    <section className="gd-card">
      <h3 className="gd-card-title">
        Top players<span className="gd-card-sub">Season averages</span>
      </h3>
      <div className="gd-grid">
        {(
          [
            [awayAbbr, away],
            [homeAbbr, home],
          ] as const
        ).map(([abbr, list]) => (
          <div key={abbr}>
            <div className="gd-list-head">{abbr}</div>
            <ul className="gd-list">
              {list.map((p) => (
                <PlayerCard key={p.espn_id} p={p} sport={sport} />
              ))}
            </ul>
          </div>
        ))}
      </div>
    </section>
  );
}
