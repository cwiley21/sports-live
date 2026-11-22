import { useState } from 'react';
import type { PlayerProfile } from '../../api/client';
import { TeamLogo, useDataTheme } from '../TeamLogo';
import { pickAccent } from '../../utils/teamColor';
import { fmtStat, isMlbPitcher, statValue, stripCols } from './playerStats';

export function teamLogoUrl(sport: string, abbr: string | null | undefined): string | null {
  if (!abbr) return null;
  return `https://a.espncdn.com/i/teamlogos/${sport}/500/${abbr.toLowerCase()}.png`;
}

function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0])
    .join('')
    .toUpperCase();
}

function statusTone(status: string | null | undefined): 'red' | 'amber' | 'yellow' | null {
  const s = (status ?? '').toLowerCase();
  if (!s || s === 'active') return null;
  if (s.includes('out') || s.includes('injured reserve') || s === 'ir' || s.includes('suspen')) return 'red';
  if (s.includes('doubtful') || s.includes('question')) return 'amber';
  return 'yellow'; // day-to-day and anything else non-active
}

export function PlayerHeader({ profile }: { profile: PlayerProfile }) {
  const theme = useDataTheme();
  const [imgFailed, setImgFailed] = useState(false);
  const accent = pickAccent(null, null, theme);
  const { status, stat_strip: strip } = profile;
  const tone = statusTone(status?.injury_status);
  const cols = stripCols(profile.sport, profile.position_abbr);
  const gp = strip
    ? profile.sport === 'mlb'
      ? (strip.derived[isMlbPitcher(profile.position_abbr) ? 'games_pitching' : 'games_batting'] ?? strip.games)
      : strip.games
    : 0;

  return (
    <header className="player-header" style={{ ['--player-accent' as string]: accent }}>
      <div className="player-header-main">
        {profile.headshot_url && !imgFailed ? (
          <img
            className="player-headshot"
            src={profile.headshot_url}
            alt={profile.name}
            onError={() => setImgFailed(true)}
          />
        ) : (
          <span className="player-headshot player-headshot-fallback" aria-hidden="true">
            {initials(profile.name)}
          </span>
        )}
        <div className="player-identity">
          <h1 className="player-name">{profile.name}</h1>
          <div className="player-meta">
            {profile.current_team_abbr && (
              <TeamLogo
                logo={teamLogoUrl(profile.sport, profile.current_team_abbr)}
                abbreviation={profile.current_team_abbr}
                size={22}
              />
            )}
            {profile.current_team_abbr && <span>{profile.current_team_abbr}</span>}
            {profile.position_abbr && <span className="player-dot">{profile.position_abbr}</span>}
            {profile.jersey && <span className="player-dot">#{profile.jersey}</span>}
            {tone && (
              <span className={`player-status player-status-${tone}`} title={status?.injury_detail ?? undefined}>
                {status?.injury_status}
              </span>
            )}
          </div>
          {tone && (status?.injury_detail || status?.expected_return) && (
            <div className="player-injury-detail muted">
              {[status?.injury_detail, status?.expected_return ? `Expected return: ${status.expected_return}` : null]
                .filter(Boolean)
                .join(' - ')}
            </div>
          )}
        </div>
      </div>

      {strip ? (
        <>
          <div className="player-strip" role="list">
            {cols.map((c) => (
              <div className="player-strip-cell" role="listitem" key={c.key}>
                <span className="player-strip-value">
                  {fmtStat(statValue(c.key, strip.derived, strip.totals), c)}
                </span>
                <span className="player-strip-label">{c.label}</span>
              </div>
            ))}
          </div>
          <div className="player-strip-note muted">
            {profile.season_label ?? strip.season} season - {gp} GP
            {profile.fallback && ` - Showing ${profile.season_label} - no games this season`}
            {profile.incomplete_seasons.includes(strip.season) && ' - Partial season (still loading)'}
          </div>
        </>
      ) : (
        <div className="player-strip-note muted">No stats yet</div>
      )}
    </header>
  );
}
