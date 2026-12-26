import { useQuery } from '@tanstack/react-query';
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { gameInsightsAPI } from '../../api/gameInsights';
import '../../styles/Swiss.css';

const fmtSigned = (v: number | null | undefined, digits = 3) => {
  if (v == null) return '—';
  return `${v >= 0 ? '+' : ''}${v.toFixed(digits)}`;
};

export function TeamRatingTrajectory({
  teamAbbr,
  season,
}: {
  teamAbbr: string;
  season?: number | null;
}) {
  const q = useQuery({
    queryKey: ['nfl-rating-trajectory', teamAbbr, season ?? 'latest'],
    queryFn: () => gameInsightsAPI.nflTeamRatingTrajectory(teamAbbr, season),
    enabled: !!teamAbbr,
    staleTime: 300_000,
  });

  const data = q.data;
  if (!data || data.points.length < 2) return null;

  const summary = data.summary;
  const deltaPositive = summary?.net_delta_4w != null ? summary.net_delta_4w >= 0 : null;

  return (
    <>
      <h2 className="ax-section__title">Rating trajectory</h2>
      <section className="sw-card" aria-label="Weekly ridge EPA trajectory">
        <div className="sw-card-head">
          <div>
            <h3 className="sw-card-title">Weekly Ridge EPA · {data.season}</h3>
            <span className="sw-card-sub">
              Opponent-adjusted EPA/play (def = EPA allowed, lower is stronger)
            </span>
          </div>
          {summary && (
            <div className="sw-traj-stats">
              <span className="sw-tag mono-solid">
                #{summary.current_rank} of {summary.rank_of}
              </span>
              <span className={`sw-tag ${summary.current_net_epa >= 0 ? 'pos' : 'neg'}`}>
                {fmtSigned(summary.current_net_epa)} Net EPA
              </span>
              {summary.net_delta_4w != null && summary.compare_week != null && (
                <span className={`sw-tag ${deltaPositive ? 'pos' : 'neg'}`}>
                  {deltaPositive ? '▲' : '▼'} {fmtSigned(summary.net_delta_4w)}
                  {summary.rank_delta_4w != null && summary.rank_delta_4w !== 0
                    ? ` (${summary.rank_delta_4w > 0 ? `+${summary.rank_delta_4w}` : summary.rank_delta_4w} rnk)`
                    : ''}{' '}
                  vs W{summary.compare_week}
                </span>
              )}
            </div>
          )}
        </div>

        <div style={{ height: 220 }}>
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data.points} margin={{ top: 8, right: 16, left: -8, bottom: 0 }}>
              <CartesianGrid stroke="var(--border-subtle)" vertical={false} />
              <XAxis
                dataKey="label"
                tick={{ fill: 'var(--text-muted)', fontSize: 10 }}
                stroke="var(--border-subtle)"
              />
              <YAxis
                tickFormatter={(v: number) => `${v >= 0 ? '+' : ''}${v.toFixed(2)}`}
                tick={{ fill: 'var(--text-muted)', fontSize: 10 }}
                stroke="var(--border-subtle)"
                width={48}
              />
              <ReferenceLine y={0} stroke="var(--border-light)" strokeDasharray="3 3" />
              <Tooltip
                contentStyle={{
                  background: 'var(--bg-elevated)',
                  border: '1px solid var(--border-light)',
                  borderRadius: 4,
                  fontSize: 11,
                  color: 'var(--text-primary)',
                }}
                formatter={(value, name) => [
                  typeof value === 'number' ? fmtSigned(value, 3) : String(value ?? '—'),
                  String(name ?? ''),
                ]}
                labelFormatter={(label, payload) => {
                  const pt = payload?.[0]?.payload as { net_rank?: number; rank_of?: number } | undefined;
                  return pt?.net_rank ? `${label} · Rank #${pt.net_rank}/${pt.rank_of}` : String(label);
                }}
              />
              <Line
                type="monotone"
                dataKey="net_epa"
                name="Net EPA"
                stroke="var(--text-bright)"
                strokeWidth={2.5}
                dot={{ r: 2.5, fill: 'var(--text-bright)' }}
                isAnimationActive={false}
              />
              <Line
                type="monotone"
                dataKey="pass_off"
                name="Pass Off"
                stroke="var(--accent-green)"
                strokeWidth={1.6}
                dot={false}
                isAnimationActive={false}
              />
              <Line
                type="monotone"
                dataKey="rush_off"
                name="Rush Off"
                stroke="var(--accent-amber)"
                strokeWidth={1.6}
                dot={false}
                isAnimationActive={false}
              />
              <Line
                type="monotone"
                dataKey="pass_def"
                name="Pass Def (allowed)"
                stroke="var(--accent-red)"
                strokeWidth={1.4}
                strokeDasharray="4 3"
                dot={false}
                isAnimationActive={false}
              />
              <Line
                type="monotone"
                dataKey="rush_def"
                name="Rush Def (allowed)"
                stroke="var(--text-muted)"
                strokeWidth={1.4}
                strokeDasharray="2 2"
                dot={false}
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>

        <div className="sw-traj-legend" aria-hidden="true">
          <span className="sw-traj-leg-item">
            <span className="sw-traj-swatch" style={{ background: 'var(--text-bright)', height: 3 }} />
            Net EPA
          </span>
          <span className="sw-traj-leg-item">
            <span className="sw-traj-swatch" style={{ background: 'var(--accent-green)' }} />
            Pass Off
          </span>
          <span className="sw-traj-leg-item">
            <span className="sw-traj-swatch" style={{ background: 'var(--accent-amber)' }} />
            Rush Off
          </span>
          <span className="sw-traj-leg-item">
            <span className="sw-traj-swatch" style={{ borderTop: '2px dashed var(--accent-red)', height: 0 }} />
            Pass Def allowed
          </span>
          <span className="sw-traj-leg-item">
            <span className="sw-traj-swatch" style={{ borderTop: '2px dotted var(--text-muted)', height: 0 }} />
            Rush Def allowed
          </span>
        </div>
      </section>
    </>
  );
}
