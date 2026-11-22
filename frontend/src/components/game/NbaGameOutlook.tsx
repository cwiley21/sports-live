import type { NbaOutlookTeam } from '../../api/nbaAnalytics';
import { useNbaOutlook } from '../../hooks/useNbaAnalytics';
import { AxError, AxSkeleton } from '../analytics/AxStates';
import '../../styles/Analytics.css';

const DASH = '—';

/** Signed one-decimal text; a value that rounds to zero carries no minus sign. */
const signed1 = (v: number): string => {
  const r = Number(v.toFixed(1));
  return `${r < 0 ? '-' : '+'}${Math.abs(r).toFixed(1)}`;
};
const num1 = (v: number | null | undefined): string => (typeof v === 'number' ? v.toFixed(1) : DASH);
const signedOrDash = (v: number | null | undefined): string => (typeof v === 'number' ? signed1(v) : DASH);
const pct1 = (p: number): string => `${(p * 100).toFixed(1)}%`;

function range(lo: number | null, hi: number | null, signed = false): string {
  if (typeof lo !== 'number' || typeof hi !== 'number') return '';
  return signed ? `${signed1(lo)} to ${signed1(hi)}` : `${lo.toFixed(1)} to ${hi.toFixed(1)}`;
}

function marginText(margin: number, home: string, away: string): string {
  if (Math.abs(margin) < 0.05) return "Pick'em";
  return `${margin > 0 ? home : away} by ${Math.abs(margin).toFixed(1)}`;
}

/** Pregame opponent-adjusted matchup card for an NBA game. */
export function NbaGameOutlook({ gameId }: { gameId: string }) {
  const q = useNbaOutlook('nba', gameId);

  if (q.isPending || q.isPlaceholderData) {
    return <AxSkeleton label="Loading matchup outlook" />;
  }
  if (q.isError) {
    return <AxError message="Could not load the matchup outlook." onRetry={() => void q.refetch()} />;
  }

  const adjusted = q.data?.adjusted ?? null;
  const proj = q.data?.projection ?? null;
  const market = q.data?.market ?? null;
  const away: NbaOutlookTeam | null = adjusted?.away ?? null;
  const home: NbaOutlookTeam | null = adjusted?.home ?? null;
  const awayAbbr = away?.abbr ?? 'Away';
  const homeAbbr = home?.abbr ?? 'Home';

  return (
    <section className="ax-root ax-outlook ax-nba-outlook" aria-label="Matchup outlook" aria-busy={q.isFetching}>
      <h2 className="ax-label">Matchup outlook</h2>

      <div className="ax-outlook__group">
        <h3 className="ax-label">Opponent-adjusted ratings</h3>
        {adjusted && home && away ? (
          <>
            <div className="ax-table-wrap">
              <table className="ax-outlook__table">
                <thead>
                  <tr>
                    <th scope="col">Measure</th>
                    <th scope="col">{awayAbbr}</th>
                    <th scope="col">{homeAbbr}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <th scope="row">Adjusted offensive rating (points per 100 possessions)</th>
                    <td>{num1(away.off_rating_adj)}</td>
                    <td>{num1(home.off_rating_adj)}</td>
                  </tr>
                  <tr>
                    <th scope="row">Adjusted defensive rating (points allowed per 100 possessions)</th>
                    <td>{num1(away.def_rating_adj)}</td>
                    <td>{num1(home.def_rating_adj)}</td>
                  </tr>
                  <tr>
                    <th scope="row">Adjusted net rating (points per 100 possessions)</th>
                    <td>{signedOrDash(away.net_rating_adj)}</td>
                    <td>{signedOrDash(home.net_rating_adj)}</td>
                  </tr>
                  <tr>
                    <th scope="row">Pace (possessions per game)</th>
                    <td>{num1(away.pace)}</td>
                    <td>{num1(home.pace)}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="ax-outlook__small">
              Adjusted for the strength of opponents faced
              {adjusted.n_games != null ? `; ${adjusted.n_games} games in the fit` : ''}.
            </p>
          </>
        ) : (
          <p className="ax-note">Adjusted ratings unavailable</p>
        )}
      </div>

      <div className="ax-outlook__group">
        <h3 className="ax-label">Projection</h3>
        {proj ? (
          <ul className="ax-outlook__driver-list">
            <li>
              Projected points: {awayAbbr} {num1(proj.away_pts)}, {homeAbbr} {num1(proj.home_pts)}
            </li>
            <li>
              Projected margin: {marginText(proj.margin_home, homeAbbr, awayAbbr)} ({homeAbbr} margin{' '}
              {signed1(proj.margin_home)} points
              {range(proj.margin_lo, proj.margin_hi, true)
                ? `; 80% range ${range(proj.margin_lo, proj.margin_hi, true)}`
                : ''}
              )
            </li>
            <li>
              Projected total: {num1(proj.total)} points
              {range(proj.total_lo, proj.total_hi) ? ` (80% range ${range(proj.total_lo, proj.total_hi)})` : ''}
            </li>
            <li>Expected possessions: {num1(proj.possessions)} per game</li>
          </ul>
        ) : (
          <p className="ax-note">Projection unavailable</p>
        )}
      </div>

      <div className="ax-outlook__group">
        <h3 className="ax-label">Market</h3>
        {market && (typeof market.total_line === 'number' || typeof market.p_home_no_vig === 'number') ? (
          <ul className="ax-outlook__driver-list">
            <li>
              Market total: {typeof market.total_line === 'number' ? `${market.total_line.toFixed(1)} points` : 'unavailable'}
            </li>
            <li>
              {homeAbbr} win probability (vig removed):{' '}
              {typeof market.p_home_no_vig === 'number' ? pct1(market.p_home_no_vig) : 'unavailable'}
            </li>
            {market.source ? <li>Source: {market.source}</li> : null}
          </ul>
        ) : (
          <p className="ax-note">Market odds unavailable</p>
        )}
      </div>
    </section>
  );
}
