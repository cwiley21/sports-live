import { Link } from 'react-router-dom';
import type { GameDetailData } from '../../api/client';
import { PUBLIC_DEMO } from '../../config/demo';
import { SPORTS, type SportId } from '../../config/sports';
import { useGameOdds } from '../../hooks/useOddsQuery';
import '../../styles/GameDetail.css';

const fmtAmerican = (v?: number | null) => (v == null ? '-' : v > 0 ? `+${v}` : `${v}`);
const fmtSpread = (v?: number | null) => (v == null ? '-' : v > 0 ? `+${v}` : `${v}`);

/** Compact, self-contained odds card shown last on the pregame preview. */
export function OddsSection({ game, sport }: { game: GameDetailData; sport: SportId }) {
  const { data: odds } = useGameOdds(sport, game.id);
  const away = game.awayTeam?.abbreviation ?? 'Away';
  const home = game.homeTeam?.abbreviation ?? 'Home';
  const isPre = (game.status?.state ?? 'pre') === 'pre';
  const hasDb = !!odds && (odds.home_ml_odds != null || odds.spread != null || odds.total != null);
  const line = game.odds;
  const hasFallback = !!line && (line.details != null || line.spread != null || line.overUnder != null);
  const cta = isPre && !PUBLIC_DEMO ? (
    <Link to={`/picks?game=${game.id}`} className="gd-odds-cta">
      Make a pick on the Picks page
    </Link>
  ) : null;

  if (!hasDb && !hasFallback) return cta ? <section className="gd-card gd-odds-compact">{cta}</section> : null;

  return (
    <section className="gd-card gd-odds-compact">
      <h3 className="gd-card-title gd-card-title-muted">
        Odds<span className="gd-card-sub">{hasDb && odds ? odds.source ?? 'The Odds API' : line?.provider ?? 'ESPN'}</span>
      </h3>
      {hasDb && odds ? (
        <table className="gd-table">
          <thead>
            <tr>
              <th className="gd-ls-team" />
              <th>{SPORTS[sport].spreadLabel}</th>
              <th>Moneyline</th>
              <th>Total</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td className="gd-ls-team">{away}</td>
              <td>{odds.spread != null ? fmtSpread(-odds.spread) : '-'}</td>
              <td>{fmtAmerican(odds.away_ml_odds)}</td>
              <td>{odds.total != null ? `O ${odds.total} (${fmtAmerican(odds.over_odds)})` : '-'}</td>
            </tr>
            <tr>
              <td className="gd-ls-team">{home}</td>
              <td>{fmtSpread(odds.spread)}</td>
              <td>{fmtAmerican(odds.home_ml_odds)}</td>
              <td>{odds.total != null ? `U ${odds.total} (${fmtAmerican(odds.under_odds)})` : '-'}</td>
            </tr>
          </tbody>
        </table>
      ) : (
        <div className="gd-odds-fallback">
          {line?.details && <span>{line.details}</span>}
          {line?.overUnder != null && <span>O/U {line.overUnder}</span>}
        </div>
      )}
      {cta}
    </section>
  );
}
