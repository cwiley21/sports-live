import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { useMyStats } from '../hooks/useMyStats';
import type { BetTypeStat } from '../api/stats';
import '../styles/MyStatsPage.css';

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

  return (
    <div className="stats-page">
      <section className="stats-balance">
        <span className="stats-balance-label">Betting Points</span>
        <span className="stats-balance-value">{Math.round(data.current_balance).toLocaleString()}</span>
        <span className="stats-balance-sub">{data.weekly_allotment.toLocaleString()} added each week</span>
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
                    <stop offset="0%" stopColor="var(--accent-green)" stopOpacity={0.3} />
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
                    borderRadius: 8,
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
    </div>
  );
}
