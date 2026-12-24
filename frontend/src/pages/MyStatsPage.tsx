import { useState } from 'react';
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { useMyStats } from '../hooks/useMyStats';
import type { BetTypeStat } from '../api/stats';
import '../styles/MyStatsPage.css';
import '../styles/Swiss.css';

const TYPE_LABELS: Record<BetTypeStat['type'], string> = {
  moneyline: 'Moneyline',
  spread: 'Spread',
  over_under: 'Over/Under',
  sgp_power: 'SGP Power',
  sgp_flex: 'SGP Flex',
  parlay: 'Parlay',
};

const formatWeek = (iso: string) => {
  const d = new Date(`${iso.slice(0, 10)}T00:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
};

const signed = (n: number) => (n > 0 ? `+${n}` : `${n}`);
const tone = (n: number) => (n > 0 ? 'positive' : n < 0 ? 'negative' : 'neutral');

export function MyStatsPage() {
  const { data, isPending, isError, refetch } = useMyStats();
  const [sportFilter, setSportFilter] = useState<'all' | 'nfl' | 'nba' | 'mlb'>('all');

  if (isPending) {
    return (
      <div className="stats-page">
        <div className="stats-skeleton stats-skeleton-lg" />
        <div className="stats-skeleton" />
        <div className="stats-skeleton" />
      </div>
    );
  }

  if (isError || !data) {
    return (
      <div className="stats-page">
        <div className="stats-error">
          <p>Unable to load your stats.</p>
          <button type="button" className="stats-retry" onClick={() => refetch()}>
            Retry
          </button>
        </div>
      </div>
    );
  }

  const chartData = data.weekly.map((w) => ({ label: formatWeek(w.week_start), balance: w.balance }));
  const single = chartData.length === 1;
  const hasHistory = chartData.length > 0 || data.by_type.length > 0;
  const wins = data.wins ?? 0;
  const losses = data.losses ?? 0;
  const recent = (data.recent_picks ?? []).filter(
    (p) => sportFilter === 'all' || p.sport.toLowerCase() === sportFilter,
  );

  return (
    <div className="stats-page" style={{ maxWidth: 960 }}>
      <div className="sw-scores-top" style={{ marginBottom: 0 }}>
        <h1 className="sw-scores-h1">My Stats</h1>
        <span className="sw-tag">{data.weekly_allotment.toLocaleString()} pts / week</span>
      </div>

      <section className="sw-kpi-row" aria-label="Performance summary">
        <div className="sw-kpi">
          <div className="sw-kpi-label">Betting Points</div>
          <div className="sw-kpi-value">{Math.round(data.current_balance).toLocaleString()}</div>
          <div className="sw-kpi-sub">Season {data.season} · Week {data.week}</div>
        </div>
        <div className="sw-kpi">
          <div className="sw-kpi-label">Overall Record</div>
          <div className="sw-kpi-value">{wins}-{losses}</div>
          <div className="sw-kpi-sub">
            {data.win_rate != null ? `${data.win_rate.toFixed(1)}% win rate` : 'No settled picks yet'}
          </div>
        </div>
        <div className="sw-kpi">
          <div className="sw-kpi-label">ROI</div>
          <div className={`sw-kpi-value ${data.roi_pct == null ? '' : data.roi_pct > 0 ? 'pos' : data.roi_pct < 0 ? 'neg' : ''}`}>
            {data.roi_pct != null ? `${data.roi_pct > 0 ? '+' : ''}${data.roi_pct.toFixed(1)}%` : '—'}
          </div>
          <div className="sw-kpi-sub">
            {data.total_staked ? `${data.total_staked.toLocaleString()} pts staked` : 'No stakes settled'}
          </div>
        </div>
        <div className="sw-kpi">
          <div className="sw-kpi-label">Net Points</div>
          <div className={`sw-kpi-value ${(data.total_net ?? 0) > 0 ? 'pos' : (data.total_net ?? 0) < 0 ? 'neg' : ''}`}>
            {signed(Math.round(data.total_net ?? 0))}
          </div>
          <div className="sw-kpi-sub">CLV pending T-60 snapshots</div>
        </div>
      </section>

      {!hasHistory && <div className="stats-empty">Make a pick to start your history</div>}

      {chartData.length > 0 && (
        <section className="stats-card">
          <h2>Balance history</h2>
          <div className="stats-chart">
            <ResponsiveContainer width="100%" height={220}>
              <AreaChart data={chartData} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
                <defs>
                  <linearGradient id="balanceFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="var(--accent-green)" stopOpacity={0.28} />
                    <stop offset="100%" stopColor="var(--accent-green)" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid stroke="var(--border-subtle)" vertical={false} />
                <XAxis
                  dataKey="label"
                  tick={{ fill: 'var(--text-muted)', fontSize: 12 }}
                  stroke="var(--border-subtle)"
                  tickLine={false}
                />
                <YAxis
                  tick={{ fill: 'var(--text-muted)', fontSize: 12 }}
                  stroke="var(--border-subtle)"
                  tickLine={false}
                  width={48}
                  domain={['auto', 'auto']}
                />
                <Tooltip
                  contentStyle={{
                    background: 'var(--bg-elevated)',
                    border: '1px solid var(--border-light)',
                    borderRadius: 6,
                    color: 'var(--text-primary)',
                  }}
                  labelStyle={{ color: 'var(--text-secondary)' }}
                  formatter={(v) => [`${Number(v).toLocaleString()} pts`, 'Balance']}
                />
                <Area
                  type="monotone"
                  dataKey="balance"
                  stroke="var(--accent-green)"
                  strokeWidth={2}
                  fill="url(#balanceFill)"
                  dot={single ? { r: 5, fill: 'var(--accent-green)', stroke: 'var(--accent-green)' } : false}
                  activeDot={{ r: 5 }}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </section>
      )}

      {data.by_type.length > 0 && (
        <section className="stats-card">
          <h2>By bet type</h2>
          <ul className="stats-types">
            {data.by_type.map((row) => (
              <li key={row.type} className="stats-type-row">
                <span className="stats-type-name">{TYPE_LABELS[row.type] ?? row.type}</span>
                <span className="stats-type-record">
                  {row.wins}-{row.losses}
                </span>
                <span className={`stats-type-net ${tone(row.net_points)}`}>{signed(row.net_points)} pts</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {(data.recent_picks?.length ?? 0) > 0 && (
        <section className="sw-card">
          <div className="sw-card-head">
            <h2 className="sw-card-title">Recent Settled Picks</h2>
            <div className="sw-pills" role="group" aria-label="Filter recent picks by sport">
              {(['all', 'nfl', 'nba', 'mlb'] as const).map((sp) => (
                <button
                  key={sp}
                  type="button"
                  className={`sw-pill ${sportFilter === sp ? 'active' : ''}`}
                  style={{ padding: '3px 8px', fontSize: 10 }}
                  onClick={() => setSportFilter(sp)}
                >
                  {sp === 'all' ? 'All' : sp.toUpperCase()}
                </button>
              ))}
            </div>
          </div>
          {recent.length === 0 ? (
            <p className="ax-note" style={{ margin: 0 }}>No settled picks for this sport yet.</p>
          ) : (
            <table className="sw-table">
              <thead>
                <tr>
                  <th>Sport</th>
                  <th>Game</th>
                  <th>Pick</th>
                  <th className="r">Stake</th>
                  <th className="r">Result</th>
                </tr>
              </thead>
              <tbody>
                {recent.map((p) => (
                  <tr key={p.id}>
                    <td><span className="sw-tag">{p.sport.toUpperCase()}</span></td>
                    <td className="sw-strong">{p.game_name}</td>
                    <td>{p.pick}</td>
                    <td className="r sw-dim">{p.stake} pts</td>
                    <td className={`r ${p.won ? 'sw-pos' : 'sw-neg'}`}>
                      {p.won ? 'W' : 'L'} · {signed(p.net_points)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </div>
  );
}
