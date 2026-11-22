import { useMemo } from 'react';
import { Link } from 'react-router-dom';
import { CartesianGrid, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, XAxis, YAxis } from 'recharts';
import type { QuadrantTeam } from '../../api/nbaAnalytics';
import { TeamLogo } from '../TeamLogo';
import { formatValue, ordinal } from '../analytics/axFormat';
import { nbaSampleLine } from './nbaFormat';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsNba.css';

/** Highlight key for a team dot or table row; the page keeps one key for bars, rows and dots. */
export const nbaTeamKey = (id: string) => `team:${id}`;

interface NbaQuadrantProps {
  teams: QuadrantTeam[];
  /** ESPN id of the page team. */
  selectedId: string;
  highlightKey?: string | null;
  onHover?: (key: string | null) => void;
  onSelect?: (key: string) => void;
}

interface Pt {
  id: string;
  abbr: string;
  x: number;
  y: number;
  isPage: boolean;
  isActive: boolean;
}

// The NFL quadrant is typed to EPA, so these three helpers are copied rather than imported.
const usableTeam = (t: QuadrantTeam) => t.usable && t.off_value != null && t.def_value != null;

function mean(xs: number[]): number {
  return xs.reduce((a, b) => a + b, 0) / (xs.length || 1);
}

/** Symmetric axis around the league mean, padded 10%. */
function domainOf(vals: number[], center: number): [number, number] {
  const m = Math.max(0.01, ...vals.map((v) => Math.abs(v - center))) * 1.1;
  return [center - m, center + m];
}

const tick = (v: number) => v.toFixed(1);

/**
 * Offense rating (x, right is better) against defensive rating allowed (y, inverted so up is better
 * defence) for all 30 teams. Dots are not focusable; the table above the chart is the keyboard and
 * screen-reader route (UI-SPEC Quadrant spec).
 */
export function NbaQuadrant({ teams, selectedId, highlightKey, onHover, onSelect }: NbaQuadrantProps) {
  const rows = useMemo(() => teams.filter(usableTeam), [teams]);
  const hoverId = highlightKey?.startsWith('team:') ? highlightKey.slice(5) : null;
  const activeId = hoverId ?? selectedId;
  const stats = useMemo(() => {
    const cx = mean(rows.map((t) => t.off_value as number));
    const cy = mean(rows.map((t) => t.def_value as number));
    return {
      cx,
      cy,
      dx: domainOf(rows.map((t) => t.off_value as number), cx),
      dy: domainOf(rows.map((t) => t.def_value as number), cy),
    };
  }, [rows]);
  if (rows.length === 0) return null;

  const pts: Pt[] = rows.map((t) => ({
    id: t.id,
    abbr: t.abbr,
    x: t.off_value as number,
    y: t.def_value as number,
    isPage: t.id === selectedId,
    isActive: t.id === activeId,
  }));
  const active = rows.find((t) => t.id === activeId) ?? rows.find((t) => t.id === selectedId) ?? rows[0];
  const page = rows.find((t) => t.id === selectedId);
  const corner = page
    ? `${(page.off_value as number) >= stats.cx ? 'strong' : 'weak'} offense, ${
        (page.def_value as number) <= stats.cy ? 'strong' : 'weak'
      } defense`
    : 'league positions';

  const shape = (props: { cx?: number; cy?: number; payload?: Pt }) => {
    const { cx, cy, payload } = props;
    if (cx == null || cy == null || !payload) return <g />;
    const handlers = {
      onMouseEnter: () => onHover?.(nbaTeamKey(payload.id)),
      onMouseLeave: () => onHover?.(null),
      onClick: () => onSelect?.(nbaTeamKey(payload.id)),
    };
    if (payload.isPage && page) {
      return (
        <g {...handlers} style={{ cursor: 'pointer' }}>
          <circle cx={cx} cy={cy} r={16} fill="var(--bg-card)" stroke="var(--ax-accent)" strokeWidth={2} />
          <foreignObject x={cx - 14} y={cy - 14} width={28} height={28}>
            <TeamLogo logo={page.team.logo} logoDark={page.team.logo_dark} abbreviation={payload.abbr} size={28} />
          </foreignObject>
        </g>
      );
    }
    return (
      <g {...handlers} style={{ cursor: 'pointer' }}>
        <circle
          cx={cx}
          cy={cy}
          r={payload.isActive ? 6 : 4}
          fill="var(--text-muted)"
          stroke={payload.isActive ? 'var(--text-primary)' : 'none'}
          strokeWidth={2}
        />
        {payload.isActive ? (
          <text x={cx} y={cy - 10} textAnchor="middle" fontSize={11} fill="var(--text-primary)">
            {payload.abbr}
          </text>
        ) : null}
      </g>
    );
  };

  const sample = nbaSampleLine(active.n, 'possessions');
  return (
    <div className="ax-quad axn-quad">
      <NbaQuadTable rows={rows} activeKey={highlightKey} onHover={onHover} />
      <div
        className="ax-quad__chart"
        role="img"
        aria-label={`Offensive rating versus defensive rating allowed, in points per 100 possessions, for all ${rows.length} teams. ${page?.abbr ?? 'This team'} is in the ${corner} corner.`}
      >
        <span className="ax-label ax-quad__cap ax-quad__cap--tl">Strong defense, weak offense</span>
        <span className="ax-label ax-quad__cap ax-quad__cap--tr">Strong offense, strong defense</span>
        <span className="ax-label ax-quad__cap ax-quad__cap--bl">Weak offense, weak defense</span>
        <span className="ax-label ax-quad__cap ax-quad__cap--br">Strong offense, weak defense</span>
        <ResponsiveContainer width="100%" height="100%">
          <ScatterChart margin={{ top: 16, right: 16, bottom: 8, left: 8 }}>
            <CartesianGrid stroke="var(--border-subtle)" strokeOpacity={0.4} />
            <XAxis type="number" dataKey="x" domain={stats.dx} tick={{ fill: 'var(--text-muted)', fontSize: 11 }} tickFormatter={tick} />
            <YAxis type="number" dataKey="y" domain={stats.dy} reversed tick={{ fill: 'var(--text-muted)', fontSize: 11 }} tickFormatter={tick} width={44} />
            <ReferenceLine x={stats.cx} stroke="var(--text-secondary)" strokeDasharray="4 3" />
            <ReferenceLine y={stats.cy} stroke="var(--text-secondary)" strokeDasharray="4 3" />
            <Scatter data={pts} shape={shape} isAnimationActive={false} />
          </ScatterChart>
        </ResponsiveContainer>
      </div>
      <p className="ax-note ax-quad__readout" aria-hidden="true">
        {active.abbr} · Offense {formatValue(active.off_value, 'rating')}
        {active.off_rank != null ? ` (${ordinal(active.off_rank)})` : ''} · Defense allowed{' '}
        {formatValue(active.def_value, 'rating')}
        {active.def_rank != null ? ` (${ordinal(active.def_rank)})` : ''}
        {sample ? ` · ${sample}` : ''}
      </p>
    </div>
  );
}

function NbaQuadTable({
  rows,
  activeKey,
  onHover,
}: {
  rows: QuadrantTeam[];
  activeKey?: string | null;
  onHover?: (key: string | null) => void;
}) {
  return (
    <details className="ax-quad__details">
      <summary>See all 30 teams as a table</summary>
      <div className="ax-table-wrap">
        <table className="ax-table">
          <thead>
            <tr>
              <th scope="col">Team</th>
              <th scope="col">Off rating</th>
              <th scope="col">Def rating allowed</th>
              <th scope="col">Off rank</th>
              <th scope="col">Def rank</th>
              <th scope="col">Sample</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((t) => (
              <tr
                key={t.id}
                className={activeKey === nbaTeamKey(t.id) ? 'is-highlighted' : undefined}
                onMouseEnter={() => onHover?.(nbaTeamKey(t.id))}
                onMouseLeave={() => onHover?.(null)}
              >
                <th scope="row">
                  <Link to={`/teams/nba/${t.id}`} className="axn-quad__link">
                    {t.team.name}
                  </Link>
                </th>
                <td>{formatValue(t.off_value, 'rating')}</td>
                <td>{formatValue(t.def_value, 'rating')}</td>
                <td>{t.off_rank != null ? ordinal(t.off_rank) : ''}</td>
                <td>{t.def_rank != null ? ordinal(t.def_rank) : ''}</td>
                <td>{nbaSampleLine(t.n, 'possessions')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
