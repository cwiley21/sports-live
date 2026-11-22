import type { CSSProperties, Key } from 'react';
import { Line, LineChart, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { FormPoint } from '../../api/nflAnalytics';
import '../../styles/Analytics.css';

interface AxFormChartProps {
  form: FormPoint[];
  band: { p25: number; p75: number; mean: number } | null;
  /** 5 or 10 under L5/L10; null for the whole season. */
  windowSize: number | null;
  accentColor?: string;
  summaryLabel: string;
  metricKey: string;
  highlightKey?: string | null;
  onHover?: (key: string | null) => void;
  onSelect?: (key: string) => void;
}

function shortDate(iso: string | null): string {
  if (!iso) return '-'; // the schema allows a game without a date; never render "Jan 1"
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

interface DotProps {
  cx?: number;
  cy?: number;
  payload?: FormPoint & { i: number };
}

/** Per-game values for one metric with the league middle band and mean. */
export function AxFormChart({
  form,
  band,
  windowSize,
  accentColor,
  summaryLabel,
  metricKey,
  highlightKey,
  onHover,
  onSelect,
}: AxFormChartProps) {
  const data = form.filter((p) => p.value != null).map((p, i) => ({ ...p, i }));
  if (data.length === 0) return null;
  const highlighted = highlightKey === metricKey;
  const stroke = accentColor ?? 'var(--ax-accent)';

  const renderDot = (props: DotProps & { key?: Key | null }) => {
    const { cx, cy, payload } = props;
    if (cx == null || cy == null || !payload) return <g key={props.key ?? undefined} />;
    const faded = windowSize != null && !payload.in_window;
    return (
      <circle
        key={payload?.i ?? props.key ?? undefined}
        cx={cx}
        cy={cy}
        r={highlighted ? 6 : 3.5}
        fill={stroke}
        stroke={stroke}
        opacity={faded ? 0.4 : 1}
        style={{ cursor: 'pointer' }}
        onMouseEnter={() => onHover?.(metricKey)}
        onMouseLeave={() => onHover?.(null)}
        onClick={() => onSelect?.(metricKey)}
      />
    );
  };

  return (
    <div
      className={`ax-form${highlighted ? ' is-highlighted' : ''}`}
      role="img"
      aria-label={summaryLabel}
      style={{ '--ax-accent': accentColor } as CSSProperties}
    >
      <ResponsiveContainer width="100%" height={160}>
        <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
          <XAxis dataKey="i" hide />
          <YAxis
            width={40}
            tick={{ fill: 'var(--text-muted)', fontSize: 11 }}
            stroke="var(--border-subtle)"
            tickLine={false}
            domain={['auto', 'auto']}
            tickFormatter={(v: number) => String(Math.round(v * 100) / 100)}
          />
          <Tooltip
            contentStyle={{
              background: 'var(--bg-elevated)',
              border: '1px solid var(--border-light)',
              borderRadius: 8,
              color: 'var(--text-primary)',
              fontSize: 11,
              fontFamily: 'var(--font-display)',
            }}
            labelFormatter={(_, payload) => {
              const p = payload?.[0]?.payload as FormPoint | undefined;
              return p ? `${shortDate(p.date)} vs ${p.opp_abbr ?? '-'}` : '';
            }}
            formatter={(v) => [String(Math.round(Number(v) * 100) / 100), summaryLabel]}
          />
          {band ? (
            <ReferenceArea y1={band.p25} y2={band.p75} fill="var(--bg-elevated)" fillOpacity={0.8} ifOverflow="extendDomain" />
          ) : null}
          {band ? (
            <ReferenceLine y={band.mean} stroke="var(--text-secondary)" strokeDasharray="4 3" ifOverflow="extendDomain" />
          ) : null}
          <Line
            type="monotone"
            dataKey="value"
            stroke={stroke}
            strokeWidth={2}
            dot={renderDot}
            activeDot={{ r: 6 }}
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
