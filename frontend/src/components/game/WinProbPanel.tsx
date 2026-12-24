import { useQuery } from '@tanstack/react-query';
import {
  Area,
  AreaChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { gameInsightsAPI } from '../../api/gameInsights';
import '../../styles/Swiss.css';

function driveTone(res: string): string {
  const r = res.toLowerCase();
  if (r.includes('touchdown')) return 'td';
  if (r.includes('field goal')) return 'fg';
  if (r.includes('turnover') || r.includes('interception') || r.includes('fumble') || r.includes('downs')) return 'to';
  return '';
}

function shortDriveRes(res: string): string {
  const r = res.toLowerCase();
  if (r.includes('touchdown')) return 'TD';
  if (r.includes('field goal')) return 'FG';
  if (r.includes('punt')) return 'PUNT';
  if (r.includes('downs')) return 'DOWNS';
  if (r.includes('turnover') || r.includes('interception') || r.includes('fumble')) return 'TO';
  if (r.includes('end of half')) return 'HALF';
  return res.slice(0, 6).toUpperCase() || '—';
}

export function WinProbPanel({
  gameId,
  awayAbbr,
  homeAbbr,
}: {
  gameId: string;
  awayAbbr?: string;
  homeAbbr?: string;
}) {
  const q = useQuery({
    queryKey: ['nfl-win-prob', gameId],
    queryFn: () => gameInsightsAPI.nflWinProb(gameId),
    staleTime: 300_000,
  });

  const data = q.data;
  if (!data || !data.available || data.plays.length === 0) return null;

  const home = data.home_team || homeAbbr || 'HOME';
  const away = data.away_team || awayAbbr || 'AWAY';
  const qMarks = [2, 3, 4].map((qtr) => data.plays.findIndex((p) => p.qtr === qtr)).filter((idx) => idx > 0);
  const topSwing = data.swings[0];

  return (
    <>
      <section className="sw-kpi-row" aria-label="Game flow summary">
        <div className="sw-kpi">
          <div className="sw-kpi-label">Plays Logged</div>
          <div className="sw-kpi-value">{data.plays.length}</div>
          <div className="sw-kpi-sub">With WP, WPA &amp; EPA</div>
        </div>
        <div className="sw-kpi">
          <div className="sw-kpi-label">Peak {home} Win Prob</div>
          <div className="sw-kpi-value pos">{data.peak_home_wp?.toFixed(1)}%</div>
          <div className="sw-kpi-sub">Started at {data.start_home_wp?.toFixed(1)}%</div>
        </div>
        <div className="sw-kpi">
          <div className="sw-kpi-label">Lowest {home} Win Prob</div>
          <div className="sw-kpi-value">{data.low_home_wp?.toFixed(1)}%</div>
          <div className="sw-kpi-sub">Favored {away} at trough</div>
        </div>
        <div className="sw-kpi">
          <div className="sw-kpi-label">Biggest Swing</div>
          <div className="sw-kpi-value">
            {topSwing ? `${topSwing.wpa > 0 ? '+' : ''}${topSwing.wpa.toFixed(1)}% WPA` : '—'}
          </div>
          <div className="sw-kpi-sub">
            {topSwing ? `Q${topSwing.qtr} · ${topSwing.team} ${topSwing.play_type}` : '—'}
          </div>
        </div>
      </section>

      <div className="sw-grid-recap">
        <section className="sw-card">
          <div className="sw-card-head">
            <h3 className="sw-card-title">Win Probability · {home} vs {away}</h3>
            <span className="sw-card-sub">Above 50% favors {home} · {data.plays.length} plays</span>
          </div>
          <div style={{ height: 260 }}>
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={data.plays} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
                <defs>
                  <linearGradient id="swWpFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="var(--accent-green)" stopOpacity={0.28} />
                    <stop offset="100%" stopColor="var(--accent-green)" stopOpacity={0.02} />
                  </linearGradient>
                </defs>
                <CartesianGrid stroke="var(--border-subtle)" vertical={false} />
                <XAxis
                  dataKey="idx"
                  tick={false}
                  axisLine={{ stroke: 'var(--border-light)' }}
                  label={{ value: 'Game progression (Q1 → Q4)', position: 'insideBottom', offset: 0, fill: 'var(--text-muted)', fontSize: 10 }}
                />
                <YAxis
                  domain={[0, 100]}
                  ticks={[0, 25, 50, 75, 100]}
                  tickFormatter={(v) => `${v}%`}
                  tick={{ fill: 'var(--text-muted)', fontSize: 10 }}
                  stroke="var(--border-subtle)"
                />
                <ReferenceLine y={50} stroke="var(--border-accent)" strokeDasharray="4 4" />
                {qMarks.map((x, idx) => (
                  <ReferenceLine
                    key={idx}
                    x={x}
                    stroke="var(--border-subtle)"
                    label={{ value: `Q${idx + 2}`, position: 'insideTopRight', fill: 'var(--text-muted)', fontSize: 10 }}
                  />
                ))}
                <Tooltip
                  contentStyle={{
                    background: 'var(--bg-elevated)',
                    border: '1px solid var(--border-light)',
                    borderRadius: 4,
                    fontSize: 11,
                  }}
                  formatter={(v) => [`${v}% ${home}`, 'Win Prob']}
                />
                <Area
                  type="monotone"
                  dataKey="home_wp"
                  stroke="var(--text-bright)"
                  strokeWidth={2}
                  fill="url(#swWpFill)"
                  isAnimationActive={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </section>

        <section className="sw-card">
          <div className="sw-card-head">
            <h3 className="sw-card-title">Top WPA / EPA Swings</h3>
            <span className="sw-card-sub">Highest-leverage plays</span>
          </div>
          <table className="sw-table">
            <thead>
              <tr>
                <th>Qtr</th>
                <th>Play</th>
                <th className="r">EPA</th>
                <th className="r">WPA</th>
              </tr>
            </thead>
            <tbody>
              {data.swings.map((s, i) => (
                <tr key={i}>
                  <td className="sw-dim">Q{s.qtr}</td>
                  <td>
                    <span className="sw-strong">{s.team}</span>{' '}
                    <span style={{ textTransform: 'capitalize' }}>{s.play_type}</span>
                    {s.yards_gained > 0 ? <span className="sw-dim"> · {s.yards_gained} yd</span> : null}
                  </td>
                  <td className={`r ${s.epa >= 0 ? 'sw-pos' : 'sw-neg'}`}>
                    {s.epa > 0 ? '+' : ''}
                    {s.epa.toFixed(2)}
                  </td>
                  <td className={`r ${s.wpa >= 0 ? 'sw-pos' : 'sw-neg'}`}>
                    {s.wpa > 0 ? '+' : ''}
                    {s.wpa.toFixed(1)}%
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      </div>

      {data.drives && data.drives.length > 0 && (
        <section className="sw-card">
          <div className="sw-card-head">
            <h3 className="sw-card-title">Key Drives Timeline</h3>
            <span className="sw-card-sub">{data.drives.length} drives summarized</span>
          </div>
          <div className="sw-drive-strip">
            {data.drives.slice(0, 12).map((d) => (
              <div key={d.drive} className={`sw-drive-pill ${driveTone(d.result)}`}>
                <div className="sw-drive-top">
                  <span>D{d.drive}</span>
                  <span>{d.team}</span>
                </div>
                <div className="sw-drive-res">{shortDriveRes(d.result)}</div>
                <div className="sw-drive-yds">
                  {d.yards} yd · {d.plays} pl
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </>
  );
}
