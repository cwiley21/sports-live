import { useQuery } from '@tanstack/react-query';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { gameInsightsAPI, type TeamTrendsSide, type TrendBucket } from '../../api/gameInsights';
import { teamsAPI, type GameDetailData } from '../../api/client';
import type { SportId } from '../../config/sports';
import '../../styles/Swiss.css';

const fmtMl = (v?: number | null) => (v == null ? '—' : v > 0 ? `+${v}` : `${v}`);
const fmtSpr = (v?: number | null) => (v == null ? '—' : v > 0 ? `+${v}` : `${v}`);

const fmtAts = (b: TrendBucket) => {
  const { w, l, p } = b.ats;
  if (w + l + p === 0) return '—';
  return p > 0 ? `${w}-${l}-${p}` : `${w}-${l}`;
};

const fmtOu = (b: TrendBucket) => {
  const { o, u, p } = b.ou;
  if (o + u + p === 0) return '—';
  return p > 0 ? `${o}-${u}-${p}` : `${o}-${u}`;
};

const atsTone = (b: TrendBucket) => {
  const { w, l } = b.ats;
  if (w + l < 3) return '';
  return w > l ? 'sw-pos' : l > w ? 'sw-neg' : '';
};

const ouTone = (b: TrendBucket) => {
  const { o, u } = b.ou;
  if (o + u < 3) return '';
  return o > u ? 'sw-pos' : u > o ? 'sw-neg' : '';
};

const badgeClass = (s: string) => {
  const v = s.toLowerCase();
  if (v.startsWith('out')) return 'neg';
  if (v.startsWith('quest') || v.startsWith('doubt')) return 'warn';
  return '';
};

const abbrStatus = (s: string) => {
  const v = s.toLowerCase();
  if (v.startsWith('out')) return 'O';
  if (v.startsWith('doubt')) return 'D';
  if (v.startsWith('quest')) return 'Q';
  if (v.startsWith('inj')) return 'IR';
  return s.slice(0, 2).toUpperCase();
};

export function GameContextCards({ game, sport }: { game: GameDetailData; sport: SportId }) {
  const ctxQ = useQuery({
    queryKey: ['game-context', sport, game.id],
    queryFn: () => gameInsightsAPI.nflContext(game.id),
    enabled: sport === 'nfl',
    staleTime: 60_000,
  });

  const homeId = game.homeTeam?.id;
  const awayId = game.awayTeam?.id;
  const vsQ = useQuery({
    queryKey: ['team-vs', sport, awayId, homeId],
    queryFn: () => teamsAPI.vsTeam(sport as 'nfl' | 'nba', awayId!, homeId!, undefined, 6),
    enabled: (sport === 'nfl' || sport === 'nba') && !!homeId && !!awayId,
    staleTime: 300_000,
  });

  const ctx = ctxQ.data;
  const venue = ctx?.venue;
  const wx = ctx?.weather;
  const oddsSum = ctx?.odds_summary;
  const oddsHist = ctx?.odds_history ?? [];
  const injuries = ctx?.injuries ?? [];
  const h2hNfl = ctx?.h2h ?? [];
  const h2hGeneric = vsQ.data?.games ?? [];
  const trends = ctx?.team_trends;

  const restEdge =
    venue?.home_rest != null && venue?.away_rest != null && venue.home_rest !== venue.away_rest
      ? `${venue.home_rest > venue.away_rest ? venue.home_team : venue.away_team} +${Math.abs(
          venue.home_rest - venue.away_rest,
        )}d`
      : null;

  const hasStrip = !!(venue || wx || oddsSum);
  const hasLineChart = oddsHist.some((p) => p.home_implied != null) && oddsHist.length >= 2;
  const hasH2h = h2hNfl.length > 0 || h2hGeneric.length > 0;
  const hasTrends = !!(trends && (trends.away || trends.home));

  if (!hasStrip && !injuries.length && !hasH2h && !hasLineChart && !hasTrends) return null;

  const roofNorm = (venue?.roof ?? '').toLowerCase();
  const isDomeGame = roofNorm === 'dome' || roofNorm === 'closed';
  const isOutdoorGame = roofNorm === 'outdoors' || roofNorm === 'open';
  const currSpread = oddsSum?.curr_spread ?? null;

  const renderTrendsPanel = (side: TeamTrendsSide, role: 'away' | 'home') => {
    const isFav = currSpread != null && currSpread !== 0 && (role === 'home' ? currSpread < 0 : currSpread > 0);
    const isDog = currSpread != null && currSpread !== 0 && (role === 'home' ? currSpread > 0 : currSpread < 0);
    const teamRest = role === 'home' ? venue?.home_rest : venue?.away_rest;
    const oppRest = role === 'home' ? venue?.away_rest : venue?.home_rest;
    const hasRestEdge = teamRest != null && oppRest != null && teamRest > oppRest;
    const hasShortRest = teamRest != null && teamRest <= 6;

    const rows: { key: string; label: string; bucket: TrendBucket; active?: boolean }[] = [
      { key: 'overall', label: 'Overall', bucket: side.overall },
      { key: 'home', label: 'Home', bucket: side.splits.home, active: role === 'home' },
      { key: 'away', label: 'Away', bucket: side.splits.away, active: role === 'away' },
      { key: 'favorite', label: 'Favorite', bucket: side.splits.favorite, active: isFav },
      { key: 'underdog', label: 'Underdog', bucket: side.splits.underdog, active: isDog },
      { key: 'dome', label: 'Dome', bucket: side.splits.dome, active: isDomeGame },
      { key: 'outdoors', label: 'Outdoors', bucket: side.splits.outdoors, active: isOutdoorGame },
      { key: 'rest_edge', label: 'Rest Edge', bucket: side.splits.rest_edge, active: hasRestEdge },
      { key: 'short_rest', label: 'Short Rest', bucket: side.splits.short_rest, active: hasShortRest },
    ];

    return (
      <div className="sw-trends-panel" key={role}>
        <div className="sw-trends-head">
          <span className="sw-trends-team">
            {side.team} ({role === 'away' ? 'Away' : 'Home'})
          </span>
          <span className="sw-trends-span">
            {side.season_span} · {side.games}g
          </span>
        </div>
        <table className="sw-table">
          <thead>
            <tr>
              <th>Situation</th>
              <th className="r">ATS</th>
              <th className="r">O/U</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key} className={r.active ? 'sw-split-active' : undefined}>
                <td>{r.label}</td>
                <td className={`r ${atsTone(r.bucket) || (r.bucket.games === 0 ? 'sw-dim' : '')}`}>
                  {fmtAts(r.bucket)}
                </td>
                <td className={`r ${ouTone(r.bucket) || (r.bucket.games === 0 ? 'sw-dim' : '')}`}>
                  {fmtOu(r.bucket)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  };

  return (
    <>
      {hasStrip && (
        <section className="sw-kpi-row" aria-label="Game context">
          <div className="sw-kpi">
            <div className="sw-kpi-label">Venue</div>
            <div className="sw-kpi-value" style={{ textTransform: 'capitalize' }}>
              {venue?.roof ?? game.venue ?? 'TBD'}
            </div>
            <div className="sw-kpi-sub">
              {[game.venue, venue?.surface, venue?.div_game ? 'Division' : null].filter(Boolean).join(' · ') || '—'}
            </div>
          </div>
          <div className="sw-kpi">
            <div className="sw-kpi-label">Forecast {wx?.lead_label ? `(${wx.lead_label})` : ''}</div>
            <div className="sw-kpi-value">
              {wx?.temp_f != null ? `${wx.temp_f.toFixed(1)}°F` : '—'}
              {wx?.wind_mph != null ? ` · ${wx.wind_mph.toFixed(1)} mph` : ''}
            </div>
            <div className="sw-kpi-sub">
              {wx?.precip_prob != null ? `${Math.round(wx.precip_prob)}% precip chance` : 'Open-Meteo unavailable'}
            </div>
          </div>
          <div className="sw-kpi">
            <div className="sw-kpi-label">Rest Advantage</div>
            <div className={`sw-kpi-value ${restEdge ? 'pos' : ''}`}>{restEdge ?? 'Even'}</div>
            <div className="sw-kpi-sub">
              {venue?.home_rest != null && venue?.away_rest != null
                ? `${venue.home_team} ${venue.home_rest}d · ${venue.away_team} ${venue.away_rest}d`
                : 'Normal rest'}
            </div>
          </div>
          <div className="sw-kpi">
            <div className="sw-kpi-label">Consensus Line</div>
            <div className="sw-kpi-value">
              {oddsSum?.curr_spread != null
                ? `${game.homeTeam?.abbreviation ?? 'Home'} ${fmtSpr(oddsSum.curr_spread)}`
                : '—'}
              {oddsSum?.curr_total != null ? ` · ${oddsSum.curr_total}` : ''}
            </div>
            <div className="sw-kpi-sub">
              {oddsSum?.spread_delta != null
                ? `Spread Δ ${oddsSum.spread_delta > 0 ? '+' : ''}${oddsSum.spread_delta.toFixed(1)} since open`
                : `${oddsHist.length} snapshot${oddsHist.length === 1 ? '' : 's'}`}
            </div>
          </div>
        </section>
      )}

      {(hasLineChart || injuries.length > 0) && (
        <div className={hasLineChart && injuries.length > 0 ? 'sw-grid-2' : undefined}>
          {hasLineChart && (
            <section className="sw-card">
              <div className="sw-card-head">
                <h3 className="sw-card-title">Odds Line Movement</h3>
                <span className="sw-card-sub">
                  {game.homeTeam?.abbreviation ?? 'Home'} implied win prob · {oddsHist.length} snapshots
                </span>
              </div>
              <div style={{ height: 150 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={oddsHist} margin={{ top: 8, right: 16, left: -12, bottom: 0 }}>
                    <CartesianGrid stroke="var(--border-subtle)" vertical={false} />
                    <XAxis dataKey="t" tick={{ fill: 'var(--text-muted)', fontSize: 10 }} stroke="var(--border-subtle)" />
                    <YAxis
                      domain={['dataMin - 2', 'dataMax + 2']}
                      tickFormatter={(v) => `${v}%`}
                      tick={{ fill: 'var(--text-muted)', fontSize: 10 }}
                      stroke="var(--border-subtle)"
                    />
                    <Tooltip
                      contentStyle={{
                        background: 'var(--bg-elevated)',
                        border: '1px solid var(--border-light)',
                        borderRadius: 4,
                        fontSize: 11,
                      }}
                    />
                    <Line
                      type="monotone"
                      dataKey="home_implied"
                      name="Implied %"
                      stroke="var(--text-bright)"
                      strokeWidth={2}
                      dot={{ r: 3, fill: 'var(--text-bright)' }}
                      isAnimationActive={false}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
              {oddsSum && (
                <table className="sw-table" style={{ marginTop: 8 }}>
                  <thead>
                    <tr>
                      <th>Market</th>
                      <th className="r">Open</th>
                      <th className="r">Current</th>
                      <th className="r">Delta</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className="sw-strong">Spread ({game.homeTeam?.abbreviation ?? 'Home'})</td>
                      <td className="r">{fmtSpr(oddsSum.open_spread)}</td>
                      <td className="r">{fmtSpr(oddsSum.curr_spread)}</td>
                      <td className={`r ${oddsSum.spread_delta ? 'sw-warn' : 'sw-dim'}`}>
                        {oddsSum.spread_delta != null ? `${oddsSum.spread_delta > 0 ? '+' : ''}${oddsSum.spread_delta}` : '—'}
                      </td>
                    </tr>
                    <tr>
                      <td className="sw-strong">Moneyline ({game.homeTeam?.abbreviation ?? 'H'} / {game.awayTeam?.abbreviation ?? 'A'})</td>
                      <td className="r">{fmtMl(oddsSum.open_home_ml)} / {fmtMl(oddsSum.open_away_ml)}</td>
                      <td className="r">{fmtMl(oddsSum.curr_home_ml)} / {fmtMl(oddsSum.curr_away_ml)}</td>
                      <td className={`r ${oddsSum.implied_delta_pp ? (oddsSum.implied_delta_pp > 0 ? 'sw-pos' : 'sw-neg') : 'sw-dim'}`}>
                        {oddsSum.implied_delta_pp != null
                          ? `${oddsSum.implied_delta_pp > 0 ? '+' : ''}${oddsSum.implied_delta_pp}pp`
                          : '—'}
                      </td>
                    </tr>
                    <tr>
                      <td className="sw-strong">Total</td>
                      <td className="r">{oddsSum.open_total ?? '—'}</td>
                      <td className="r">{oddsSum.curr_total ?? '—'}</td>
                      <td className={`r ${oddsSum.total_delta ? 'sw-warn' : 'sw-dim'}`}>
                        {oddsSum.total_delta != null ? `${oddsSum.total_delta > 0 ? '+' : ''}${oddsSum.total_delta}` : '—'}
                      </td>
                    </tr>
                  </tbody>
                </table>
              )}
            </section>
          )}

          {injuries.length > 0 && (
            <section className="sw-card">
              <div className="sw-card-head">
                <h3 className="sw-card-title">Injury Status Trend</h3>
                <span className="sw-card-sub">From pre-kickoff snapshots</span>
              </div>
              <div className="sw-inj-list">
                {injuries.map((p) => (
                  <div key={`${p.team}-${p.name}`} className="sw-inj-row">
                    <div>
                      <span className="sw-inj-name">{p.name}</span>
                      <span className="sw-inj-meta">{[p.pos, p.team].filter(Boolean).join(' · ')}</span>
                      {p.detail && <div className="sw-dim" style={{ fontSize: 10.5 }}>{p.detail}</div>}
                    </div>
                    <div className="sw-inj-steps">
                      {p.history.map((h, i) => (
                        <span key={i} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                          {i > 0 && <span className="sw-arrow">→</span>}
                          <span className={`sw-tag ${badgeClass(h.status)}`}>{h.date} {abbrStatus(h.status)}</span>
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}
        </div>
      )}

      {hasH2h && (
        <section className="sw-card">
          <div className="sw-card-head">
            <h3 className="sw-card-title">Head-to-Head History</h3>
            <span className="sw-card-sub">Recent meetings</span>
          </div>
          {h2hNfl.length > 0 ? (
            <table className="sw-table">
              <thead>
                <tr>
                  <th>Season</th>
                  <th>Matchup</th>
                  <th className="r">Result</th>
                  <th className="r">Total</th>
                </tr>
              </thead>
              <tbody>
                {h2hNfl.map((g, i) => (
                  <tr key={i}>
                    <td className="sw-dim">{g.season} W{g.week}</td>
                    <td className="sw-strong">{g.away_team} @ {g.home_team}</td>
                    <td className="r">{g.away_score}–{g.home_score}</td>
                    <td className="r sw-dim">{g.away_score + g.home_score}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <table className="sw-table">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Location</th>
                  <th className="r">Score</th>
                  <th className="r">Result</th>
                </tr>
              </thead>
              <tbody>
                {h2hGeneric.slice(0, 5).map((g, i) => (
                  <tr key={i}>
                    <td className="sw-dim">{(g.date ?? '').slice(0, 10) || g.season}</td>
                    <td className="sw-strong">{g.home_away === 'home' ? 'Home' : 'Away'}</td>
                    <td className="r">
                      {g.team.points ?? '—'}–{g.opponent.points ?? '—'}
                    </td>
                    <td className={`r ${g.result === 'W' ? 'sw-pos' : g.result === 'L' ? 'sw-neg' : 'sw-dim'}`}>
                      {g.result ?? '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {hasTrends && trends && (
        <section className="sw-card" aria-label="Situational trends">
          <div className="sw-card-head">
            <h3 className="sw-card-title">Situational Trends (ATS &amp; O/U)</h3>
            <span className="sw-card-sub">Completed games · active splits highlighted</span>
          </div>
          <div className={trends.away && trends.home ? 'sw-grid-2-eq' : undefined}>
            {trends.away && renderTrendsPanel(trends.away, 'away')}
            {trends.home && renderTrendsPanel(trends.home, 'home')}
          </div>
        </section>
      )}
    </>
  );
}
