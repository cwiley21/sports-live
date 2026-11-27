import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { CartesianGrid, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, XAxis, YAxis } from 'recharts';
import { TeamLogo } from '../TeamLogo';
import { formatValue, ordinal, rankOfText, sampleLine } from './axFormat';
import '../../styles/Analytics.css';

export const teamKey = (id: string) => `team:${id}`;

/** Structural team shape; both LeagueTeamEntry (NFL) and QuadrantTeam (NBA) are assignable. */
export interface QuadTeam {
  id: string;
  abbr: string;
  team: { name: string; logo?: string | null; logo_dark?: string | null };
  off_value: number | null;
  def_value: number | null;
  off_rank: number | null;
  def_rank: number | null;
  n: number | null;
  usable?: boolean;
  early_sample?: boolean;
}

export interface QuadCaptions {
  tl: string;
  tr: string;
  bl: string;
  br: string;
}

const DEFAULT_CAPTIONS: QuadCaptions = {
  tl: 'Strong defense, weak offense',
  tr: 'Strong offense, strong defense',
  bl: 'Weak offense, weak defense',
  br: 'Strong offense, weak defense',
};

interface AxQuadrantProps {
  teams: QuadTeam[];
  /** Espn id of the page team (team variant). */
  selectedId?: string;
  /** Team shown in the readout when nothing is hovered or selected (hub variant). */
  defaultActiveId?: string;
  highlightKey?: string | null;
  onHover?: (key: string | null) => void;
  onSelect?: (key: string) => void;
  variant?: 'team' | 'hub';
  xLabel?: string;
  yLabel?: string;
  formatX?: (v: number) => string;
  formatY?: (v: number) => string;
  /** Axis tick formatter for the team variant (default 2 decimals); hub ticks use formatX/formatY. */
  formatTick?: (v: number) => string;
  captions?: QuadCaptions;
  ariaLabel?: string | ((ctx: { count: number; abbr: string; corner: string }) => string);
  teamHref?: (id: string) => string;
  pointMode?: 'dot' | 'logo';
  /** Team count shown in "of N" readout text (hub variant). */
  rankOf?: number;
  /** Sample unit, e.g. plays or possessions. */
  sampleUnit?: string;
  /** Sample line builder; defaults to sampleLine. */
  sampleText?: (n: number | null, unit: string) => string;
  /** Team variant disclosure text and column headers. */
  tableSummary?: string;
  tableHeaders?: { off: string; def: string };
  tableLinkClass?: string;
  className?: string;
  onUnplottedCount?: (n: number) => void;
}

interface Pt {
  id: string;
  abbr: string;
  x: number;
  y: number;
  isPage: boolean;
  isActive: boolean;
  early: boolean;
}

const defaultFmt = (v: number) => formatValue(v, 'epa');

function mean(xs: number[]): number {
  return xs.reduce((a, b) => a + b, 0) / (xs.length || 1);
}

/** Symmetric axis around the league mean, padded 10%. */
function domainOf(vals: number[], center: number): [number, number] {
  const m = Math.max(0.01, ...vals.map((v) => Math.abs(v - center))) * 1.1;
  return [center - m, center + m];
}

function useIsPhone(): boolean {
  const query = '(max-width: 599px)';
  const get = () => (typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(query).matches : false);
  const [phone, setPhone] = useState(get);
  useEffect(() => {
    if (!window.matchMedia) return;
    const mq = window.matchMedia(query);
    const on = () => setPhone(mq.matches);
    on();
    mq.addEventListener('change', on);
    return () => mq.removeEventListener('change', on);
  }, []);
  return phone;
}

export function AxQuadrant({
  teams,
  selectedId,
  defaultActiveId,
  highlightKey,
  onHover,
  onSelect,
  variant = 'team',
  xLabel,
  yLabel,
  formatX = defaultFmt,
  formatY = defaultFmt,
  formatTick = (v) => v.toFixed(2),
  captions = DEFAULT_CAPTIONS,
  ariaLabel,
  teamHref = (id) => `/teams/nfl/${id}`,
  pointMode,
  rankOf,
  sampleUnit = 'plays',
  sampleText,
  tableSummary,
  tableHeaders = { off: 'Off EPA/play', def: 'Def EPA/play allowed' },
  tableLinkClass,
  className,
  onUnplottedCount,
}: AxQuadrantProps) {
  const hub = variant === 'hub';
  const mode = pointMode ?? (hub ? 'logo' : 'dot');
  const phone = useIsPhone();
  const rows = useMemo(
    () => teams.filter((t) => t.usable !== false && t.off_value != null && t.def_value != null),
    [teams],
  );
  const unplotted = teams.length - rows.length;
  useEffect(() => {
    onUnplottedCount?.(unplotted);
  }, [unplotted, onUnplottedCount]);

  const hoverId = highlightKey?.startsWith('team:') ? highlightKey.slice(5) : null;
  const fallbackId = selectedId ?? defaultActiveId ?? rows[0]?.id;
  const activeId = hoverId ?? fallbackId;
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
    isPage: selectedId != null && t.id === selectedId,
    isActive: t.id === activeId,
    early: !!t.early_sample,
  }));
  const active = rows.find((t) => t.id === activeId) ?? rows.find((t) => t.id === fallbackId) ?? rows[0];
  const page = selectedId != null ? rows.find((t) => t.id === selectedId) : undefined;
  const corner = page
    ? `${(page.off_value as number) >= stats.cx ? 'strong' : 'weak'} offense, ${
        (page.def_value as number) <= stats.cy ? 'strong' : 'weak'
      } defense`
    : 'league positions';
  const byId = new Map(teams.map((t) => [t.id, t]));
  const sample = active.n != null ? (sampleText ? sampleText(active.n, sampleUnit) : sampleLine(active.n, sampleUnit)) : '';
  const tickSize = hub ? 13 : 11;
  const tickFill = hub ? 'var(--hub-text-secondary)' : 'var(--text-muted)';
  const refStroke = hub ? 'var(--hub-text-secondary)' : 'var(--text-secondary)';

  const shape = (props: { cx?: number; cy?: number; payload?: Pt }) => {
    const { cx, cy, payload } = props;
    if (cx == null || cy == null || !payload) return <g />;
    const handlers = {
      onMouseEnter: () => onHover?.(teamKey(payload.id)),
      onMouseLeave: () => onHover?.(null),
      onClick: () => onSelect?.(teamKey(payload.id)),
    };
    const t = byId.get(payload.id);
    if (!hub) {
      if (payload.isPage) {
        return (
          <g {...handlers} style={{ cursor: 'pointer' }}>
            <circle cx={cx} cy={cy} r={16} fill="var(--bg-card)" stroke="var(--ax-accent)" strokeWidth={2} />
            <foreignObject x={cx - 14} y={cy - 14} width={28} height={28}>
              <TeamLogo logo={t?.team.logo} logoDark={t?.team.logo_dark} abbreviation={payload.abbr} size={28} />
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
    }
    // Hub variant.
    const showLogo = mode === 'logo' && (!phone || payload.isActive);
    const ring = payload.isActive ? 'var(--hub-accent-text)' : payload.early ? 'var(--hub-text-secondary)' : 'none';
    const opacity = payload.early ? 0.7 : 1;
    return (
      <g {...handlers} style={{ cursor: 'pointer' }} opacity={opacity}>
        {showLogo ? (
          <>
            <circle
              cx={cx}
              cy={cy}
              r={13}
              fill="var(--bg-card)"
              stroke={ring}
              strokeWidth={payload.isActive ? 2 : 1}
              strokeDasharray={payload.early && !payload.isActive ? '3 2' : undefined}
            />
            {t?.team.logo || t?.team.logo_dark ? (
              <foreignObject x={cx - 10} y={cy - 10} width={20} height={20}>
                <TeamLogo logo={t.team.logo} logoDark={t.team.logo_dark} abbreviation={payload.abbr} size={20} />
              </foreignObject>
            ) : (
              <text x={cx} y={cy + 4} textAnchor="middle" fontSize={9} fontWeight={700} fill="var(--text-primary)">
                {payload.abbr}
              </text>
            )}
          </>
        ) : (
          <circle
            cx={cx}
            cy={cy}
            r={payload.isActive ? 6 : 4}
            fill="var(--hub-text-secondary)"
            stroke={ring === 'none' ? 'none' : ring}
            strokeWidth={2}
            strokeDasharray={payload.early && !payload.isActive ? '2 2' : undefined}
          />
        )}
      </g>
    );
  };

  const defaultAria = `Offense versus defense for all ${rows.length} teams. ${page?.abbr ?? 'This team'} is in the ${corner} corner.`;
  const ariaText =
    typeof ariaLabel === 'function'
      ? ariaLabel({ count: rows.length, abbr: page?.abbr ?? 'This team', corner })
      : ariaLabel ?? (hub ? defaultAria : `Offense versus defense EPA per play for all teams. ${page?.abbr ?? 'This team'} is in the ${corner} corner.`);

  const chart = (
    <div className="ax-quad__chart" role="img" aria-label={ariaText} onMouseLeave={hub ? () => onHover?.(null) : undefined}>
      <span className="ax-label ax-quad__cap ax-quad__cap--tl">{captions.tl}</span>
      <span className="ax-label ax-quad__cap ax-quad__cap--tr">{captions.tr}</span>
      <span className="ax-label ax-quad__cap ax-quad__cap--bl">{captions.bl}</span>
      <span className="ax-label ax-quad__cap ax-quad__cap--br">{captions.br}</span>
      <ResponsiveContainer width="100%" height="100%">
        <ScatterChart margin={{ top: 16, right: 16, bottom: 8, left: 8 }}>
          <CartesianGrid stroke="var(--border-subtle)" strokeOpacity={0.4} />
          <XAxis type="number" dataKey="x" domain={stats.dx} tick={{ fill: tickFill, fontSize: tickSize }} tickFormatter={(v: number) => (hub ? formatX(v) : formatTick(v))} />
          <YAxis type="number" dataKey="y" domain={stats.dy} reversed tick={{ fill: tickFill, fontSize: tickSize }} tickFormatter={(v: number) => (hub ? formatY(v) : formatTick(v))} width={44} />
          <ReferenceLine x={stats.cx} stroke={refStroke} strokeDasharray="4 3" />
          <ReferenceLine y={stats.cy} stroke={refStroke} strokeDasharray="4 3" />
          <Scatter data={pts} shape={shape} isAnimationActive={false} />
        </ScatterChart>
      </ResponsiveContainer>
    </div>
  );

  if (hub) {
    const total = rankOf ?? rows.length;
    const offRank = active.off_rank != null ? `, ${rankOfText(active.off_rank, total)}` : '';
    const defRank = active.def_rank != null ? `, ${rankOfText(active.def_rank, total)}` : '';
    return (
      <div className={`ax-quad ax-quad--hub ${className ?? ''}`.trim()}>
        {xLabel || yLabel ? (
          <p className="ax-quad__axes hub-axes">
            {xLabel ? <span>{xLabel}</span> : null}
            {yLabel ? <span>{yLabel}</span> : null}
          </p>
        ) : null}
        {chart}
        <p className="hub-readout ax-quad__readout" aria-live="polite">
          {active.abbr} · Offense {formatX(active.off_value as number)}
          {offRank} · Defense allowed {formatY(active.def_value as number)}
          {defRank}
          {sample ? ` · ${sample}` : ''}
          {active.early_sample ? ' · early sample' : ''}{' '}
          <Link to={teamHref(active.id)} className="hub-readout__link">
            Open team page
          </Link>
        </p>
        {unplotted > 0 ? (
          <p className="ax-note hub-note">{unplotted} teams are not plotted until they have enough games.</p>
        ) : null}
      </div>
    );
  }

  return (
    <div className={`ax-quad ${className ?? ''}`.trim()}>
      <QuadTable
        rows={rows}
        activeKey={highlightKey}
        onHover={onHover}
        summary={tableSummary ?? 'See all 32 teams as a table'}
        headers={tableHeaders}
        teamHref={teamHref}
        linkClass={tableLinkClass}
        formatX={formatX}
        formatY={formatY}
        sampleUnit={sampleUnit}
        sampleText={sampleText}
      />
      {chart}
      <p className="ax-note ax-quad__readout" aria-hidden="true">
        {active.abbr} · Offense {formatX(active.off_value as number)}
        {active.off_rank != null ? ` (${ordinal(active.off_rank)})` : ''} · Defense allowed {formatY(active.def_value as number)}
        {active.def_rank != null ? ` (${ordinal(active.def_rank)})` : ''}
        {sample ? ` · ${sample}` : ''}
      </p>
    </div>
  );
}

function QuadTable({
  rows,
  activeKey,
  onHover,
  summary,
  headers,
  teamHref,
  linkClass,
  formatX,
  formatY,
  sampleUnit,
  sampleText,
}: {
  rows: QuadTeam[];
  activeKey?: string | null;
  onHover?: (key: string | null) => void;
  summary: string;
  headers: { off: string; def: string };
  teamHref: (id: string) => string;
  linkClass?: string;
  formatX: (v: number) => string;
  formatY: (v: number) => string;
  sampleUnit: string;
  sampleText?: (n: number | null, unit: string) => string;
}) {
  return (
    <details className="ax-quad__details">
      <summary>{summary}</summary>
      <div className="ax-table-wrap">
        <table className="ax-table">
          <thead>
            <tr>
              <th scope="col">Team</th>
              <th scope="col">{headers.off}</th>
              <th scope="col">{headers.def}</th>
              <th scope="col">Off rank</th>
              <th scope="col">Def rank</th>
              <th scope="col">Sample</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((t) => (
              <tr
                key={t.id}
                className={activeKey === teamKey(t.id) ? 'is-highlighted' : undefined}
                onMouseEnter={() => onHover?.(teamKey(t.id))}
                onMouseLeave={() => onHover?.(null)}
              >
                <th scope="row">
                  <Link to={teamHref(t.id)} className={linkClass}>
                    {t.team.name}
                  </Link>
                </th>
                <td>{t.off_value != null ? formatX(t.off_value) : ''}</td>
                <td>{t.def_value != null ? formatY(t.def_value) : ''}</td>
                <td>{t.off_rank != null ? ordinal(t.off_rank) : ''}</td>
                <td>{t.def_rank != null ? ordinal(t.def_rank) : ''}</td>
                <td>{sampleText ? sampleText(t.n, sampleUnit) : sampleLine(t.n, sampleUnit)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
