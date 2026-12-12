import type { CSSProperties } from 'react';
import type { Team } from '../../api/client';
import type { NbaOutlookTeam } from '../../api/nbaAnalytics';
import { useNbaOutlook } from '../../hooks/useNbaAnalytics';
import { pickAccent } from '../../utils/teamColor';
import { TeamLogo, useDataTheme } from '../TeamLogo';
import { AxError, AxSkeleton } from '../analytics/AxStates';
import { AxLowerThird } from '../analytics/AxLowerThird';
import { AxNumeralStrip, AxNumeralTile } from '../analytics/AxNumeralTile';
import '../../styles/Analytics.css';

// Hover definitions, matching the NFL card (ANALYTICS-UI-DIRECTION principle 5).
const DEFS = {
  rating: 'Rating: points scored (offense) or allowed (defense) per 100 possessions.',
  adjusted: 'Adjusted: the rating after removing the strength of the opponents faced, against an average opponent.',
  raw: 'Raw: season-to-date rating before any opponent adjustment.',
  range: 'The 80% range is where the margin or total should land about 4 times in 5, based on past fit error.',
  market: 'Sportsbook moneyline converted to a win probability, with the vig removed.',
} as const;

const DASH = '—';

/** Signed one-decimal text; a value that rounds to zero carries no minus sign. */
const signed1 = (v: number): string => {
  const r = Number(v.toFixed(1));
  return `${r < 0 ? '-' : '+'}${Math.abs(r).toFixed(1)}`;
};
const num1 = (v: number | null | undefined): string => (typeof v === 'number' ? v.toFixed(1) : DASH);
const signedOrDash = (v: number | null | undefined): string => (typeof v === 'number' ? signed1(v) : DASH);
const pct1 = (p: number): string => `${(p * 100).toFixed(1)}%`;

/** Favoured team and points ("BOS -3.5"), or a pick'em when the model sees no gap. */
function marginText(margin: number, home: string, away: string): string {
  if (Math.abs(margin) < 0.05) return "Pick'em";
  return `${margin > 0 ? home : away} -${Math.abs(margin).toFixed(1)}`;
}

function RatingsTable({ team }: { team: NbaOutlookTeam }) {
  const rows = [
    { id: 'off', label: 'Offensive rating', raw: num1(team.off_rating_raw), adj: num1(team.off_rating_adj) },
    { id: 'def', label: 'Defensive rating (allowed)', raw: num1(team.def_rating_raw), adj: num1(team.def_rating_adj) },
    { id: 'net', label: 'Net rating', raw: signedOrDash(team.net_rating_raw), adj: signedOrDash(team.net_rating_adj) },
  ];
  return (
    <table className="ax-outlook__table">
      <caption className="ax-label">{team.abbr ?? DASH}</caption>
      <thead>
        <tr>
          <th scope="col">Unit</th>
          <th scope="col" title={DEFS.raw}>
            Raw
          </th>
          <th scope="col" title={DEFS.adjusted}>
            Adjusted
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.id}>
            <th scope="row" title={DEFS.rating}>
              {r.label}
            </th>
            <td>{r.raw}</td>
            <td>{r.adj}</td>
          </tr>
        ))}
        <tr>
          <th scope="row">Pace (possessions per game)</th>
          <td colSpan={2}>{num1(team.pace)}</td>
        </tr>
      </tbody>
    </table>
  );
}

interface NbaGameOutlookProps {
  gameId: string;
  /** Teams from the game page, for logos and accent colors (the outlook API carries neither). */
  awayTeam?: Team | null;
  homeTeam?: Team | null;
}

/** Pregame opponent-adjusted matchup card for an NBA game, styled like the NFL outlook. */
export function NbaGameOutlook({ gameId, awayTeam = null, homeTeam = null }: NbaGameOutlookProps) {
  const theme = useDataTheme();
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
  const away = adjusted?.away ?? null;
  const home = adjusted?.home ?? null;
  const awayAbbr = away?.abbr ?? awayTeam?.abbreviation ?? 'Away';
  const homeAbbr = home?.abbr ?? homeTeam?.abbreviation ?? 'Home';

  const awayAccent = pickAccent(awayTeam?.color, awayTeam?.alternateColor, theme);
  const homeAccent = pickAccent(homeTeam?.color, homeTeam?.alternateColor, theme);
  const style = { '--accent-away': awayAccent, '--accent-home': homeAccent, '--ax-accent': awayAccent } as CSSProperties;
  const pMarket = typeof market?.p_home_no_vig === 'number' ? market.p_home_no_vig : null;
  const totalLine = typeof market?.total_line === 'number' ? market.total_line : null;
  const hasMarginRange = typeof proj?.margin_lo === 'number' && typeof proj?.margin_hi === 'number';
  const hasTotalRange = typeof proj?.total_lo === 'number' && typeof proj?.total_hi === 'number';

  return (
    <section
      className="ax-root ax-outlook ax-nba-outlook"
      style={style}
      aria-label="Matchup outlook"
      aria-busy={q.isFetching}
    >
      <AxLowerThird
        as="h2"
        accent={awayAccent}
        title="Matchup outlook"
        subtitle={`${awayAbbr} at ${homeAbbr}`}
        media={
          awayTeam || homeTeam ? (
            <span className="ax-outlook__logos">
              <TeamLogo logo={awayTeam?.logo} logoDark={awayTeam?.logoDark} abbreviation={awayAbbr} size={40} />
              <span className="ax-outlook__at">at</span>
              <TeamLogo logo={homeTeam?.logo} logoDark={homeTeam?.logoDark} abbreviation={homeAbbr} size={40} />
            </span>
          ) : undefined
        }
      />

      {proj ? (
        <div className="ax-outlook__model" role="group" aria-label="Model projection against the market">
          <AxNumeralStrip>
            <AxNumeralTile
              index={0}
              lead
              accent={homeAccent}
              value={marginText(proj.margin_home, homeAbbr, awayAbbr)}
              caption="Projected margin"
              sample={
                hasMarginRange
                  ? `80% range: ${homeAbbr} margin ${signed1(proj.margin_lo as number)} to ${signed1(proj.margin_hi as number)}`
                  : undefined
              }
              reference={
                <span className="ax-chip" title={DEFS.range}>
                  {homeAbbr} margin {signed1(proj.margin_home)}
                </span>
              }
            />
            <AxNumeralTile
              index={1}
              accent={homeAccent}
              value={`${proj.total.toFixed(1)} points`}
              caption="Projected total"
              sample={[
                `${awayAbbr} ${proj.away_pts.toFixed(1)}, ${homeAbbr} ${proj.home_pts.toFixed(1)} points`,
                hasTotalRange ? `80% range: ${(proj.total_lo as number).toFixed(1)} to ${(proj.total_hi as number).toFixed(1)}` : '',
              ]
                .filter(Boolean)
                .join('; ')}
              reference={
                <span className="ax-chip ax-outlook__total-market">
                  {totalLine !== null
                    ? `Market total ${totalLine.toFixed(1)} (${signed1(proj.total - totalLine)} vs market)`
                    : 'Market total unavailable'}
                </span>
              }
            />
            <AxNumeralTile
              index={2}
              accent={homeAccent}
              value={pMarket !== null ? pct1(pMarket) : DASH}
              caption={`${homeAbbr} win probability (market)`}
              sample={`Expected pace: ${proj.possessions.toFixed(1)} possessions`}
              reference={
                <span className="ax-chip" title={DEFS.market}>
                  {pMarket !== null ? 'Vig removed' : 'Market odds unavailable'}
                </span>
              }
            />
          </AxNumeralStrip>
          <p className="ax-outlook__small">
            {adjusted?.n_games != null ? `Fit on ${adjusted.n_games} games. ` : ''}
            {pMarket !== null ? `Market: ${market?.source ?? 'sportsbook'} moneyline, vig removed.` : ''}
          </p>
        </div>
      ) : (
        <div className="ax-outlook__model">
          <p className="ax-note">Projection unavailable</p>
        </div>
      )}

      <div className="ax-outlook__group ax-outlook__adjusted">
        <h3 className="ax-label" title={DEFS.adjusted}>
          Adjusted vs raw
        </h3>
        {away && home ? (
          <>
            <div className="ax-outlook__tables">
              <RatingsTable team={away} />
              <RatingsTable team={home} />
            </div>
            <p className="ax-outlook__small">
              Points per 100 possessions, adjusted for the strength of opponents faced
              {adjusted?.n_games != null ? `; ${adjusted.n_games} games in the fit` : ''}.
            </p>
          </>
        ) : (
          <p className="ax-note">Adjusted ratings unavailable</p>
        )}
      </div>
    </section>
  );
}
