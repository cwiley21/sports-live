import { Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { OverviewTrendPoint } from '../../api/client';
import { fmtInnings } from './playerStats';

function shortDate(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

/** Last-N game values for one stat with a season-average reference line. */
export default function TrendChart({
  label,
  statKey,
  points,
  seasonAvg,
}: {
  label: string;
  statKey: string;
  points: OverviewTrendPoint[];
  seasonAvg: number | null;
}) {
  // Keep numeric outs for accurate spacing and the average reference line.
  const isInnings = statKey === 'pit_outs';
  const formatValue = (value: number) => isInnings ? fmtInnings(value) : String(value);
  const data = points.map((p, i) => ({ ...p, i }));
  return (
    <div className="trend-chart-body">
      <ResponsiveContainer width="100%" height={120}>
        <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
          <XAxis dataKey="i" hide />
          <YAxis
            width={32}
            allowDecimals={!isInnings}
            tickFormatter={formatValue}
            tick={{ fill: 'var(--text-muted)', fontSize: 10 }}
            stroke="var(--border-subtle)"
            tickLine={false}
            domain={['auto', 'auto']}
          />
          <Tooltip
            contentStyle={{
              background: 'var(--bg-elevated)',
              border: '1px solid var(--border-light)',
              borderRadius: 8,
              color: 'var(--text-primary)',
              fontSize: 12,
            }}
            labelFormatter={(_, payload) => {
              const p = payload?.[0]?.payload as OverviewTrendPoint | undefined;
              return p ? `${shortDate(p.date)} vs ${p.opp_abbr ?? '-'}` : '';
            }}
            formatter={(v) => [isInnings ? fmtInnings(Number(v)) : String(v), label]}
          />
          {seasonAvg != null && (
            <ReferenceLine
              y={seasonAvg}
              stroke="var(--accent-amber)"
              strokeDasharray="4 3"
              label={{ value: 'Avg', fill: 'var(--accent-amber)', fontSize: 10, position: 'insideTopRight' }}
            />
          )}
          <Line
            type="monotone"
            dataKey="value"
            stroke="var(--accent-green)"
            strokeWidth={2}
            dot={{ r: 3, fill: 'var(--accent-green)', stroke: 'var(--accent-green)' }}
            activeDot={{ r: 5 }}
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
