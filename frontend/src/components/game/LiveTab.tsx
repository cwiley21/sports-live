import type { GameDetailData } from '../../api/client';
import { SPORTS, periodBadge, type SportId } from '../../config/sports';
import { useGamePlays } from '../../hooks/useGamesQuery';
import { MyPicksPanel } from './MyPicksPanel';
import { DriveChart } from './DriveChart';
import '../../styles/GameDetail.css';

function scoreLine(game: GameDetailData): string | null {
  const a = game.awayTeam;
  const h = game.homeTeam;
  if (a?.score == null || h?.score == null) return null;
  return `${a.abbreviation ?? 'Away'} ${a.score}, ${h.abbreviation ?? 'Home'} ${h.score}`;
}

export function LiveTab({ game, sport }: { game: GameDetailData; sport: SportId }) {
  const cfg = SPORTS[sport];
  const { data: playsData } = useGamePlays(sport, game.id, 50, 0);
  const sit = game.situation;
  const status = game.status;
  const possTeam = [game.awayTeam, game.homeTeam].find((t) => t?.id && t.id === sit?.possession);
  const lastPlay = game.lastPlay ?? sit?.lastPlay;
  // Newest first. Backend order is unspecified, so sort by index only if needed: assume chronological and reverse.
  const plays = [...(playsData?.plays ?? [])].reverse();

  return (
    <>
      <MyPicksPanel gameId={game.id} compact live />

      <section className="gd-card gd-situation">
        <div className="gd-situation-top">
          <span className="gd-situation-period">
            {sport === 'mlb' && status?.detail
              ? status.detail
              : status?.period
                ? periodBadge(sport, status.period)
                : ''}
          </span>
          <span className="gd-situation-clock">{status?.clock}</span>
          {sit?.isRedZone && cfg.hasSituation && <span className="gd-chip gd-chip-red">Red zone</span>}
        </div>
        {cfg.hasSituation && (
          <div className="gd-situation-row">
            {possTeam?.abbreviation && <span className="gd-chip">{possTeam.abbreviation} ball</span>}
            {sit?.downDistanceText && <span className="gd-situation-dd">{sit.downDistanceText}</span>}
            {!sit?.downDistanceText && sit?.down ? (
              <span className="gd-situation-dd">
                {sit.down} &amp; {sit.distance ?? '-'}
              </span>
            ) : null}
          </div>
        )}
        {lastPlay && <p className="gd-last-play">{lastPlay}</p>}
      </section>

      {sport === 'nfl' && (
        <section className="gd-card">
          <DriveChart
            gameId={game.id}
            isLive={status?.state === 'in'}
            awayAbbr={game.awayTeam?.abbreviation}
            homeAbbr={game.homeTeam?.abbreviation}
            scoreLine={scoreLine(game)}
          />
        </section>
      )}

      <section className="gd-card">
        <h3 className="gd-card-title">Play feed</h3>
        {plays.length === 0 ? (
          <div className="gd-muted">No plays yet</div>
        ) : (
          <ul className="gd-plays">
            {plays.map((p, i) => (
              <li key={p.id ?? `${p.period}-${p.clock}-${i}`} className={`gd-play ${p.scoringPlay ? 'is-scoring' : ''}`}>
                <span className="gd-play-time">
                  {p.period ? periodBadge(sport, p.period) : ''} {p.clock ?? ''}
                </span>
                <span className="gd-play-text">{p.text}</span>
                {p.scoringPlay && p.awayScore != null && p.homeScore != null && (
                  <span className="gd-play-score">
                    {p.awayScore}-{p.homeScore}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </>
  );
}
