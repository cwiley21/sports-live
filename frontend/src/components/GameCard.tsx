import { useEffect, useRef, useState, type CSSProperties, type KeyboardEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import '../styles/GameCard.css';
import { prefetchGame } from '../hooks/useGamesQuery';
import { preloadGameDetail } from '../routes/lazyPages';
import type { Game, Team } from '../api/client';
import type { ScoreContextEntry } from '../api/gameInsights';
import { SPORTS, periodBadge, type SportId } from '../config/sports';
import { pickAccent } from '../utils/teamColor';
import { TeamLogo, useDataTheme } from './TeamLogo';
import { PlayerLink } from './PlayerLink';
import { TeamLink } from './TeamLink';

interface GameCardProps {
  game: Game;
  sport: SportId;
  context?: ScoreContextEntry;
  onSelect: (gameId: string) => void;
  compact?: boolean;
  /** Full-width row with top performers (Scores page). */
  wide?: boolean;
}

// Adds a short-lived class when the value changes (color flash only; no layout change).
function useChangeFlash(value: number | undefined) {
  const prev = useRef(value);
  const [flash, setFlash] = useState(false);
  useEffect(() => {
    if (prev.current !== undefined && value !== undefined && prev.current !== value) {
      setFlash(true);
      const t = window.setTimeout(() => setFlash(false), 1500);
      prev.current = value;
      return () => window.clearTimeout(t);
    }
    prev.current = value;
  }, [value]);
  return flash;
}

function TeamRow({
  team,
  showScore,
  hasBall,
  winner,
  sport,
}: {
  sport: SportId;
  team: Team | null;
  showScore: boolean;
  hasBall: boolean;
  winner: boolean;
}) {
  const flash = useChangeFlash(team?.score);
  return (
    <div className={`gc-team ${winner ? 'winner' : ''}`}>
      <TeamLogo logo={team?.logo} logoDark={team?.logoDark} abbreviation={team?.abbreviation} size={32} />
      <div className="gc-team-info">
        <span className="gc-team-name">
          {(sport === 'nfl' || sport === 'nba') && team?.id ? (
            <TeamLink teamId={team.id} sport={sport} name={team.abbreviation || team.name || 'TBD'} />
          ) : (
            team?.abbreviation || team?.name || 'TBD'
          )}
          {hasBall && <span className="gc-possession" title="Possession" aria-label="Possession" />}
        </span>
        {team?.record && <span className="gc-record">{team.record}</span>}
      </div>
      <span className={`gc-score ${flash ? 'flash' : ''}`}>{showScore ? team?.score ?? 0 : ''}</span>
    </div>
  );
}

function formatKickoff(iso: string | null): string {
  if (!iso) return 'TBD';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 'TBD';
  const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  if (d.toDateString() === new Date().toDateString()) return time;
  return `${d.toLocaleDateString([], { weekday: 'short' })} ${time}`;
}

function Performers({ game, sport }: { game: Game; sport: SportId }) {
  const top = game.topPerformers;
  if (!top?.players.length) return null;
  return (
    <div className="gc-performers">
      <span className="gc-performers-title">{top.scope === 'season' ? 'Season leaders' : 'Top performers'}</span>
      <ul>
        {top.players.map((p, i) => (
          <li key={`${p.id ?? p.name}-${i}`} className="gc-performer">
            {p.headshot ? (
              <img className="gc-headshot" src={p.headshot} alt="" loading="lazy" />
            ) : (
              <span className="gc-headshot gc-headshot-empty" />
            )}
            <span className="gc-performer-text">
              <span className="gc-performer-name">
                <PlayerLink sport={sport} id={p.id} name={p.shortName || p.name} />
                <span className="gc-performer-meta">
                  {[p.category, p.teamAbbr].filter(Boolean).join(' · ')}
                </span>
              </span>
              {p.line && <span className="gc-performer-line">{p.line}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function GameCard({ game, sport, context, onSelect, compact = false, wide = false }: GameCardProps) {
  const theme = useDataTheme();
  const queryClient = useQueryClient();
  const warm = () => {
    void preloadGameDetail();
    prefetchGame(queryClient, sport, game.id);
  };
  const { homeTeam, awayTeam, status, situation, odds } = game;
  const state = status?.state;
  const isPre = state === 'pre' || (!game.isLive && state !== 'post');
  const isFinal = state === 'post';
  const showScore = !isPre;
  const cfg = SPORTS[sport];

  const lineParts: string[] = [];
  if (odds?.details) lineParts.push(odds.details);
  if (odds?.overUnder != null) lineParts.push(`O/U ${odds.overUnder}`);

  const periodText =
    status?.period && status.period > 0
      ? periodBadge(sport, status.period)
      : '';

  const isOT = sport !== 'mlb' && isFinal && /OT/i.test(status?.detail || status?.description || '');
  const mlbExtra = sport === 'mlb' && isFinal && (status?.period ?? 0) > cfg.regulationPeriods;
  const isSpring = sport === 'mlb' && game.seasonType === 1;
  const winnerId =
    isFinal && homeTeam && awayTeam
      ? homeTeam.score > awayTeam.score
        ? homeTeam.id
        : awayTeam.score > homeTeam.score
          ? awayTeam.id
          : null
      : null;
  const possession = cfg.hasSituation && game.isLive ? situation?.possession : null;
  const redZone = cfg.hasSituation && game.isLive && !!situation?.isRedZone;

  const awayAccent = pickAccent(awayTeam?.color, awayTeam?.alternateColor, theme);
  const homeAccent = pickAccent(homeTeam?.color, homeTeam?.alternateColor, theme);
  const style = { '--accent-away': awayAccent, '--accent-home': homeAccent } as CSSProperties;

  const handleKey = (e: KeyboardEvent) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      onSelect(game.id);
    }
  };

  return (
    <div
      className={`gc ${compact ? 'compact' : ''} ${wide ? 'wide' : ''} ${game.isLive ? 'live' : ''} ${redZone ? 'redzone' : ''}`}
      style={style}
      onClick={() => onSelect(game.id)}
      onKeyDown={handleKey}
      onMouseEnter={warm}
      onFocus={warm}
      onTouchStart={warm}
      role="button"
      tabIndex={0}
    >
      <div className="gc-teams">
        <TeamRow
          sport={sport}
          team={awayTeam}
          showScore={showScore}
          hasBall={!!possession && possession === awayTeam?.id}
          winner={!!winnerId && winnerId === awayTeam?.id}
        />
        <TeamRow
          sport={sport}
          team={homeTeam}
          showScore={showScore}
          hasBall={!!possession && possession === homeTeam?.id}
          winner={!!winnerId && winnerId === homeTeam?.id}
        />
      </div>

      <div className="gc-status">
        {game.isLive ? (
          <>
            <span className="gc-live">
              <span className="gc-live-dot" />
              LIVE
            </span>
            <span className="gc-clock">
              {status?.state === 'in' && (sport === 'mlb' || /half/i.test(status.detail || '')) && status.detail
                ? status.detail
                : [periodText, status?.clock].filter(Boolean).join(' ') || status?.detail}
            </span>
            {cfg.hasSituation && situation?.downDistanceText && (
              <span className="gc-situation">{situation.downDistanceText}</span>
            )}
          </>
        ) : isFinal ? (
          <span className="gc-final">{isOT ? 'Final/OT' : mlbExtra ? `Final/${status?.period}` : 'Final'}</span>
        ) : (
          <>
            <span className="gc-kickoff">{formatKickoff(game.startTime)}</span>
            {lineParts.length > 0 && (
              <span className="gc-line">
                {lineParts.join(' · ')}
                {odds?.provider && <span className="gc-provider">{odds.provider}</span>}
              </span>
            )}
          </>
        )}
        {isSpring && <span className="gc-pill">{cfg.preseasonLabel}</span>}
        {context && (context.weather || context.rest_edge || (context.spread_move != null && context.spread_move !== 0) || context.roof) && (
          <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', justifyContent: 'flex-end', marginTop: 4 }}>
            {context.weather?.temp_f != null ? (
              <span className="sw-tag">
                {Math.round(context.weather.temp_f)}°F
                {context.weather.wind_mph != null ? ` · ${Math.round(context.weather.wind_mph)} mph` : ''}
              </span>
            ) : context.roof ? (
              <span className="sw-tag">{context.roof}</span>
            ) : null}
            {context.rest_edge && <span className="sw-tag pos">{context.rest_edge}</span>}
            {context.spread_move != null && context.spread_move !== 0 && (
              <span className="sw-tag warn">
                Spr {context.spread_move > 0 ? `+${context.spread_move}` : context.spread_move}
              </span>
            )}
          </div>
        )}
      </div>

      {wide && <Performers game={game} sport={sport} />}
    </div>
  );
}
