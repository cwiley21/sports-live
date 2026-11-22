import { useState, type CSSProperties } from 'react';
import type { Outlook, OutlookAdjustedTeam, WindowId } from '../../api/nflAnalytics';
import { useOutlook } from '../../hooks/useNflAnalytics';
import { pickAccent } from '../../utils/teamColor';
import { TeamLogo, useDataTheme } from '../TeamLogo';
import { AxAttribution } from '../analytics/AxAttribution';
import { AxChip } from '../analytics/AxChip';
import { AxLowerThird } from '../analytics/AxLowerThird';
import { AxNumeralStrip, AxNumeralTile } from '../analytics/AxNumeralTile';
import { AxTapeRow } from '../analytics/AxTapeRow';
import { AxWindowToggle } from '../analytics/AxWindowToggle';
import { formatDelta, formatValue, rankLine, sampleLine } from '../analytics/axFormat';
import '../../styles/Analytics.css';

// Hover definitions for the model terms (ANALYTICS-UI-DIRECTION principle 5).
const DEFS = {
  epa: 'EPA/play: expected points added per play. Higher is better for an offense; for a defense, lower allowed is better.',
  adjusted: 'Adjusted: EPA/play after removing the strength of the opponents faced, against an average opponent.',
  raw: 'Raw: season-to-date average EPA/play before any opponent adjustment.',
  rank: 'Rank among the fitted teams; 1st is best for that unit.',
  mismatch:
    'A mismatch is how many league standard deviations (SD) separate a unit from its opponent. A strength meets a weakness when one side is at least 0.5 SD good and the other at least 0.5 SD bad.',
  range: 'The 80% range is where the margin or win chance should land about 4 times in 5, based on past fit error.',
  edge: 'Edge: the model win probability minus the sportsbook probability with the vig removed, in percentage points.',
  drivers: 'Each term is a coefficient times plays times the margin scale, in points, so the terms add up to the projection.',
} as const;

const DASH = '—';

/** Signed one-decimal text; a value that rounds to zero carries no minus sign. */
const signed1 = (v: number): string => {
  const r = Number(v.toFixed(1));
  return `${r < 0 ? '-' : '+'}${Math.abs(r).toFixed(1)}`;
};
const pct1 = (p: number): string => `${(p * 100).toFixed(1)}%`;
const pct0 = (p: number): string => `${Math.round(p * 100)}%`;

/** Favoured team and points ("PHI -3.5"), or a pick'em when the model sees no gap. */
function marginText(o: Outlook, margin: number): string {
  if (Math.abs(margin) < 0.05) return "Pick'em";
  const fav = margin > 0 ? o.home.abbr : o.away.abbr;
  return `${fav} -${Math.abs(margin).toFixed(1)}`;
}

/** Caption line under the projected total: each side's points and the 80% range. */
function totalSample(o: Outlook, proj: NonNullable<Outlook['projection']>): string {
  const parts: string[] = [];
  if (typeof proj.home_pts === 'number' && typeof proj.away_pts === 'number') {
    parts.push(`${o.away.abbr} ${proj.away_pts.toFixed(1)}, ${o.home.abbr} ${proj.home_pts.toFixed(1)} points`);
  }
  if (typeof proj.total_lo === 'number' && typeof proj.total_hi === 'number') {
    parts.push(`80% range: ${proj.total_lo.toFixed(1)} to ${proj.total_hi.toFixed(1)}`);
  }
  return parts.join('; ');
}

function AdjustedTable({ team }: { team: OutlookAdjustedTeam }) {
  const rows = team.units.flatMap((u) => [
    { id: `${u.unit}-off`, label: `${u.label} offense`, raw: u.off_raw, adj: u.off_adjusted, rank: u.off_rank },
    { id: `${u.unit}-def`, label: `${u.label} defense (allowed)`, raw: u.def_raw, adj: u.def_adjusted, rank: u.def_rank },
  ]);
  return (
    <table className="ax-outlook__table">
      <caption className="ax-label">{team.abbr}</caption>
      <thead>
        <tr>
          <th scope="col">Unit</th>
          <th scope="col" title={DEFS.raw}>
            Raw
          </th>
          <th scope="col" title={DEFS.adjusted}>
            Adjusted
          </th>
          <th scope="col" title={DEFS.rank}>
            Rank
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.id}>
            <th scope="row" title={DEFS.epa}>
              {r.label}
            </th>
            <td>{formatValue(r.raw, 'epa') || DASH}</td>
            <td>{formatValue(r.adj, 'epa') || DASH}</td>
            <td>{rankLine(r.rank, null) || DASH}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Pregame matchup card. Renders nothing while loading, on error, or when the API has no outlook. */
export function GameOutlook({ gameId }: { gameId: string }) {
  const theme = useDataTheme();
  const [window, setWindow] = useState<WindowId>('season');
  const [highlightKey, setHighlightKey] = useState<string | null>(null);
  const q = useOutlook('nfl', gameId, window);
  const o = q.data?.outlook;
  if (!o) return null;

  const awayAccent = pickAccent(o.away.color, o.away.alternate_color, theme);
  const homeAccent = pickAccent(o.home.color, o.home.alternate_color, theme);
  const style = { '--accent-away': awayAccent, '--accent-home': homeAccent, '--ax-accent': awayAccent } as CSSProperties;
  const tiles = o.tiles.filter((t) => t.value != null && t.delta != null);
  const proj = o.projection ?? null;
  const market = o.market ?? null;
  const pMarket = typeof market?.p_home_no_vig === 'number' ? market.p_home_no_vig : null;
  const lead = o.takeaway ?? o.t6;
  const matchups = (o.unit_matchups ?? []).slice(0, 4);
  const drivers = (o.drivers ?? []).filter((d) => d.text);
  const groups = o.tape.filter((g) => g.rows.some((r) => r.away_value != null && r.home_value != null));

  return (
    <section className="ax-root ax-outlook" style={style} aria-busy={q.isFetching} aria-label="Matchup outlook">
      <AxLowerThird
        as="h2"
        accent={awayAccent}
        title="Matchup outlook"
        subtitle={`${o.away.abbr} at ${o.home.abbr}`}
        media={
          <span className="ax-outlook__logos">
            <TeamLogo logo={o.away.logo} logoDark={o.away.logo_dark} abbreviation={o.away.abbr} size={40} />
            <span className="ax-outlook__at">at</span>
            <TeamLogo logo={o.home.logo} logoDark={o.home.logo_dark} abbreviation={o.home.abbr} size={40} />
          </span>
        }
        controls={<AxWindowToggle windows={o.windows} window={window} onWindow={setWindow} />}
      />
      {lead ? <p className="ax-outlook__t6">{lead}</p> : null}
      {proj ? (
        <div className="ax-outlook__model" role="group" aria-label="Model projection against the market">
          <AxNumeralStrip>
            <AxNumeralTile
              index={0}
              lead
              accent={homeAccent}
              value={marginText(o, proj.margin_home)}
              caption="Projected margin"
              sample={`80% range: ${o.home.abbr} margin ${signed1(proj.margin_lo)} to ${signed1(proj.margin_hi)}`}
              reference={
                <span className="ax-chip" title={DEFS.range}>
                  {o.home.abbr} margin {signed1(proj.margin_home)}
                </span>
              }
            />
            <AxNumeralTile
              index={1}
              accent={homeAccent}
              value={pct1(proj.p_home)}
              caption={`${o.home.abbr} win probability`}
              sample={`80% range: ${pct0(proj.p_lo)} to ${pct0(proj.p_hi)}`}
              reference={
                market && pMarket !== null ? (
                  <span title={DEFS.edge}>
                    <AxChip
                      delta={`edge ${market.edge_pp != null ? `${signed1(market.edge_pp)} pts` : 'n/a'}`}
                      versus={`market ${pct1(pMarket)}`}
                    />
                  </span>
                ) : (
                  <span className="ax-chip">Market odds unavailable</span>
                )
              }
            />
            {typeof proj.total_pts === 'number' ? (
              <AxNumeralTile
                index={2}
                accent={homeAccent}
                value={`${proj.total_pts.toFixed(1)} points`}
                caption="Projected total"
                sample={totalSample(o, proj)}
                reference={
                  typeof market?.total_line === 'number' ? (
                    <span className="ax-chip ax-outlook__total-market">
                      Market total {market.total_line.toFixed(1)} ({signed1(proj.total_pts - market.total_line)} vs market)
                    </span>
                  ) : (
                    <span className="ax-chip ax-outlook__total-market">Market total unavailable</span>
                  )
                }
              />
            ) : null}
          </AxNumeralStrip>
          {o.track_text ? <p className="ax-note ax-outlook__track">{o.track_text}</p> : null}
          <p className="ax-outlook__small">
            {proj.n_train_games != null ? `Fit on ${proj.n_train_games} games. ` : ''}
            {market && pMarket !== null ? `Market: ${market.source ?? 'sportsbook'} moneyline, vig removed.` : ''}
          </p>
        </div>
      ) : null}
      <AxNumeralStrip hasTiles={tiles.length > 0}>
        {tiles.map((t, i) => (
          <AxNumeralTile
            key={t.key}
            index={i}
            lead={i === 0}
            accent={t.side === 'home' ? homeAccent : awayAccent}
            value={formatValue(t.value, t.format)}
            caption={t.label}
            sample={sampleLine(t.n, t.n_unit)}
            reference={
              <AxChip
                delta={formatDelta(t.delta, t.format)}
                versus="league"
                rank={rankLine(t.rank, t.rank_of) || undefined}
              />
            }
          />
        ))}
      </AxNumeralStrip>
      {groups.map((g) => (
        <div key={g.key} className="ax-outlook__group">
          <h3 className="ax-label">{g.label}</h3>
          {g.rows.map((r) => (
            <AxTapeRow
              key={r.key}
              row={r}
              awayAbbr={o.away.abbr}
              homeAbbr={o.home.abbr}
              metricKey={`${g.key}:${r.key}`}
              highlighted={highlightKey === `${g.key}:${r.key}`}
              onHover={setHighlightKey}
            />
          ))}
          {g.verdict ? <p className="ax-note">{g.verdict.text}</p> : null}
        </div>
      ))}
      {matchups.length > 0 ? (
        <div className="ax-outlook__group ax-outlook__mismatches">
          <h3 className="ax-label" title={DEFS.mismatch}>
            Biggest mismatches
          </h3>
          {matchups.map((m) => (
            <div key={m.key} className="ax-outlook__mismatch">
              <AxTapeRow
                row={m.row}
                awayAbbr={o.away.abbr}
                homeAbbr={o.home.abbr}
                metricKey={`mm:${m.key}`}
                highlighted={highlightKey === `mm:${m.key}`}
                onHover={setHighlightKey}
              />
              {m.flag ? (
                <span className="ax-chip ax-outlook__flag" title={DEFS.mismatch}>
                  Strength meets weakness
                </span>
              ) : null}
            </div>
          ))}
          <p className="ax-outlook__small">Each row compares an offense with the defense it faces.</p>
        </div>
      ) : null}
      {o.adjusted ? (
        <div className="ax-outlook__group ax-outlook__adjusted">
          <h3 className="ax-label" title={DEFS.adjusted}>
            Adjusted vs raw
          </h3>
          <div className="ax-outlook__tables">
            <AdjustedTable team={o.adjusted.away} />
            <AdjustedTable team={o.adjusted.home} />
          </div>
          <p className="ax-outlook__small">
            EPA/play, ranked among {o.adjusted.rank_of} teams
            {o.adjusted.n_games != null ? `; ${o.adjusted.n_games} games in the fit` : ''}.
          </p>
        </div>
      ) : null}
      {drivers.length > 0 ? (
        <div className="ax-outlook__group ax-outlook__drivers">
          <h3 className="ax-label" title={DEFS.drivers}>
            What moves the projection
          </h3>
          <ul className="ax-outlook__driver-list">
            {drivers.map((d) => (
              <li key={d.key}>{d.text}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <AxAttribution ftn={o.attribution.ftn} ngs={false} />
    </section>
  );
}
