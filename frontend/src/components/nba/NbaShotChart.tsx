import { useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import type { ShotPoint, ShotZone } from '../../api/nbaAnalytics';
import { formatDelta, formatValue } from '../analytics/axFormat';
import { COURT, COURT_LINES, ZONE_SHAPES, bestShotZone, zoneOpacity, zoneShape, zoneTone } from './nbaCourt';
import type { ZoneShape } from './nbaCourt';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsNba.css';

export type ShotView = 'zones' | 'points';

interface NbaShotChartProps {
  zones: ShotZone[];
  /** Makes-and-misses points in tenths of feet (loaded lazily by the profile). */
  points?: ShotPoint[];
  view: ShotView;
  /** Team accent (decorative fill only, never text). Falls back to the page's --ax-accent. */
  accent?: string | null;
  /** Zone name to outline (cross-highlighting with the zone table). */
  highlightKey?: string | null;
  onHighlight?: (zone: string | null) => void;
  /** Player or team name for the accessible label. */
  name: string;
  /** Season text such as 2025-26. */
  season: string;
}

// Label sizes in CSS pixels (UI-SPEC: zone label minimum 11px, values 13px). The SVG scales with the
// card, so the sizes are converted to feet from the measured width and stay readable at any width.
const LABEL_PX = 11;
const VALUE_PX = 13;
const LINE_HEIGHT = 1.25;
const HALO_PX = 3;
const DEFAULT_WIDTH_PX = 480;

/** Last-resort cap: the server already limits points to 2,500 (T-14-67). */
const MAX_DRAWN_POINTS = 2500;

interface LabelLine {
  kind: 'name' | 'value' | 'delta';
  text: string;
}

/** UI-SPEC Responsive: labels shrink on a narrow card, then narrow zones drop to the name only. */
function labelLines(shape: ZoneShape, zone: ShotZone, pxPerFt: number): LabelLine[] {
  const lines: LabelLine[] = shape.label.nameLines.map((text) => ({ kind: 'name', text }));
  if (shape.minDimFt * pxPerFt < 40) return lines;
  lines.push({ kind: 'value', text: formatValue(zone.pct, 'rate') });
  if (pxPerFt >= 8 && typeof zone.delta === 'number') {
    lines.push({ kind: 'delta', text: `${formatDelta(zone.delta, 'rate')} vs lg` });
  }
  return lines;
}

export function NbaShotChart({
  zones,
  points,
  view,
  accent,
  highlightKey,
  onHighlight,
  name,
  season,
}: NbaShotChartProps) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const [widthPx, setWidthPx] = useState(DEFAULT_WIDTH_PX);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return undefined;
    const measure = () => setWidthPx(el.clientWidth || DEFAULT_WIDTH_PX);
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const pxPerFt = Math.max(widthPx, 1) / COURT.width;
  const labelFt = LABEL_PX / pxPerFt;
  const valueFt = VALUE_PX / pxPerFt;
  const haloFt = HALO_PX / pxPerFt;

  // A zone with fewer than one attempt is not drawn; Backcourt has no shape. The highlighted zone is
  // moved last so its outline is never covered by a neighbour.
  const drawn = useMemo(() => {
    const items = zones
      .filter((z) => z.fga >= 1)
      .map((zone) => ({ zone, shape: zoneShape(zone.zone) }))
      .filter((d): d is { zone: ShotZone; shape: ZoneShape } => d.shape !== undefined);
    return items.sort(
      (a, b) => Number(a.zone.zone === highlightKey) - Number(b.zone.zone === highlightKey),
    );
  }, [zones, highlightKey]);

  const [makes, misses] = useMemo(() => {
    const made: ShotPoint[] = [];
    const missed: ShotPoint[] = [];
    for (const p of (points ?? []).slice(0, MAX_DRAWN_POINTS)) {
      if (!Number.isFinite(p.x) || !Number.isFinite(p.y)) continue;
      // Tenths of feet to feet; shots beyond the half-court line or the sidelines are not drawn.
      const fx = p.x / 10;
      const fy = p.y / 10;
      if (fx < COURT.xMin || fx > COURT.xMax || fy < COURT.yMin || fy > COURT.yMax) continue;
      (p.made ? made : missed).push(p);
    }
    return [made, missed] as const;
  }, [points]);

  const best = bestShotZone(zones);
  const label =
    view === 'points'
      ? `Makes and misses shot chart, ${name}, ${season}. ${makes.length + misses.length} shots plotted. ` +
        'Every zone is listed in the table above.'
      : `Shot chart by zone, ${name}, ${season}. ` +
        (best ? `Best zone ${best.zone}, ${formatValue(best.pct, 'rate')}. ` : '') +
        'Every zone is listed in the table above.';

  const style = accent ? ({ '--ax-accent': accent } as CSSProperties) : undefined;

  return (
    <div ref={wrapRef} className="axn-court" role="img" aria-label={label} style={style}>
      <svg
        className="axn-court__svg"
        viewBox="-25 -5.25 50 47"
        preserveAspectRatio="xMidYMid meet"
        aria-hidden="true"
        focusable="false"
      >
        {view === 'zones' ? (
          <g className="axn-court__zones" aria-hidden="true">
            {drawn.map(({ zone, shape }) => {
              const tone = typeof zone.delta === 'number' ? zoneTone(zone.delta) : 'none';
              const cls = [
                'axn-court__zone',
                tone === 'above' ? 'is-above' : 'is-below',
                highlightKey === zone.zone ? 'is-highlighted' : '',
              ]
                .filter(Boolean)
                .join(' ');
              return (
                <path
                  key={zone.zone}
                  d={shape.path}
                  fillRule={shape.evenOdd ? 'evenodd' : 'nonzero'}
                  className={cls}
                  style={{ fillOpacity: zoneOpacity(zone.delta) }}
                  onMouseEnter={() => onHighlight?.(zone.zone)}
                  onMouseLeave={() => onHighlight?.(null)}
                />
              );
            })}
          </g>
        ) : null}

        <g className="axn-court__lines" aria-hidden="true">
          {COURT_LINES.map((l) => (
            <path key={l.id} d={l.d} className={l.dashed ? 'axn-court__line axn-court__line--dash' : 'axn-court__line'} />
          ))}
        </g>

        {view === 'zones' ? (
          <g className="axn-court__labels" aria-hidden="true">
            {ZONE_SHAPES.map((shape) => {
              const zone = drawn.find((d) => d.shape === shape)?.zone;
              if (!zone) return null;
              const lines = labelLines(shape, zone, pxPerFt);
              const heights = lines.map((l) => (l.kind === 'value' ? valueFt : labelFt) * LINE_HEIGHT);
              const total = heights.reduce((a, b) => a + b, 0);
              let cursor = shape.label.y - total / 2;
              const { leader } = shape.label;
              return (
                <g key={shape.zone}>
                  {leader ? (
                    <>
                      <line className="axn-court__leader" x1={leader.x1} y1={leader.y1} x2={leader.x2} y2={leader.y2} />
                      <circle className="axn-court__leader-dot" cx={leader.x2} cy={leader.y2} r={0.3} />
                    </>
                  ) : null}
                  {lines.map((l, i) => {
                    const y = cursor + heights[i] / 2;
                    cursor += heights[i];
                    return (
                      <text
                        key={`${l.kind}-${i}`}
                        className={`axn-court__text axn-court__text--${l.kind}`}
                        x={shape.label.x}
                        y={y}
                        textAnchor={shape.label.anchor}
                        dominantBaseline="central"
                        fontSize={l.kind === 'value' ? valueFt : labelFt}
                        strokeWidth={haloFt}
                      >
                        {l.text}
                      </text>
                    );
                  })}
                </g>
              );
            })}
          </g>
        ) : (
          <g className="axn-court__points" aria-hidden="true">
            {misses.map((p, i) => (
              <circle key={`m${i}`} className="axn-court__miss" cx={p.x / 10} cy={p.y / 10} r={0.6} />
            ))}
            {makes.map((p, i) => (
              <circle key={`k${i}`} className="axn-court__make" cx={p.x / 10} cy={p.y / 10} r={0.6} />
            ))}
          </g>
        )}
      </svg>
    </div>
  );
}
