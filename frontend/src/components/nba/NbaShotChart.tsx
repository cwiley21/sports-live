import { useId, useMemo, useRef, useState } from 'react';
import type { ShotPoint, ShotZone } from '../../api/nbaAnalytics';
import { formatDelta, formatValue } from '../analytics/axFormat';
import { formatPts, nbaSampleLine } from './nbaFormat';
import { HEX_PROMPT, buildHexView, hexValueLine, readoutFor } from './nbaHexModel';
import {
  BasketballCourt,
  HALO_PX,
  LABEL_PX,
  VALUE_PX,
  NBA_ZONE_SHAPES,
  bestShotZone,
  prepareNbaShots,
  unitsForPx,
  useMeasuredWidth,
  buildNbaScene,
  renderScene,
  SceneSpecError,
  validateSceneSpec,
  summarizeRate,
  missingLine,
  sanitizeId,
  usePlotSelection,
  PlotTooltip,
  isDense,
  smallSampleLine,
  NBA_SMALL_SAMPLE,
} from '../../viz';
import type { NbaZoneShape, ZoneLabelSpec, ShotView, SceneSpec } from '../../viz';
import { NbaShotLegend } from './NbaShotLegend';
import { pointsSummary, zoneTableRows } from './nbaPointsSummary';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsNba.css';

export type { ShotView };

interface NbaShotChartProps {
  zones: ShotZone[];
  /** Makes-and-misses points in tenths of feet (loaded lazily by the profile). */
  points?: ShotPoint[];
  view: ShotView;
  /** Kept for caller compatibility, drives nothing (a per-team color cannot be contrast-checked on wood). */
  accent?: string | null;
  /** Zone name to outline (cross-highlighting with the zone table). */
  highlightKey?: string | null;
  onHighlight?: (zone: string | null) => void;
  /** Player or team name for the accessible label. */
  name: string;
  /** Season text such as 2025-26. */
  season: string;
  /** Shared max shots for comparison panels; overrides the chart's own maximum. */
  hexSizeMax?: number;
}

// Label sizes (LABEL_PX, VALUE_PX, HALO_PX) come from the viz module and are converted to feet from the
// measured width so they stay readable at any width.
/** Viewbox width in feet (court width plus one foot of padding per side). */
const VIEW_WIDTH_FT = 52;

type LabelLines = ZoneLabelSpec['lines'];

/**
 * The label tier a width falls in: one flag for the roomy tier (adds delta and sample lines) plus one flag per
 * zone shape for name-only. The spec depends on this string, not the raw width, so a resize inside a tier does
 * not rebuild and revalidate it (WR-05).
 */
function labelTier(pxPerFt: number): string {
  return (pxPerFt >= 8 ? 'R' : 'C') + NBA_ZONE_SHAPES.map((s) => (s.minDimFt * pxPerFt < 40 ? 'n' : 'v')).join('');
}

/** Labels shrink on a narrow card, then narrow zones drop to the name only. */
function labelLines(shape: NbaZoneShape, zone: ShotZone, tier: string, small: boolean): LabelLines {
  const lines: LabelLines = shape.label.nameLines.map((text) => ({ kind: 'name' as const, text }));
  if (tier[1 + NBA_ZONE_SHAPES.indexOf(shape)] === 'n') return lines;
  lines.push({ kind: 'value', text: formatValue(zone.pct, 'rate'), italic: small });
  if (tier[0] === 'R') {
    if (typeof zone.delta === 'number') {
      lines.push({ kind: 'delta', text: `${formatDelta(zone.delta, 'rate')} vs lg` });
    }
    const sample = nbaSampleLine(zone.fga, 'shots');
    if (sample) lines.push({ kind: 'sample', text: sample });
  }
  return lines;
}

export function NbaShotChart({
  zones,
  points,
  view,
  highlightKey,
  onHighlight,
  name,
  season,
  hexSizeMax,
}: NbaShotChartProps) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const widthPx = useMeasuredWidth(wrapRef);
  const pxPerFt = Math.max(widthPx, 1) / VIEW_WIDTH_FT;
  const tier = labelTier(pxPerFt);
  const labelUnits = {
    name: unitsForPx(LABEL_PX, VIEW_WIDTH_FT, widthPx),
    value: unitsForPx(VALUE_PX, VIEW_WIDTH_FT, widthPx),
    halo: unitsForPx(HALO_PX, VIEW_WIDTH_FT, widthPx),
  };

  const prepared = useMemo(() => prepareNbaShots(points), [points]);
  const drawnCount = prepared.drawn.length;

  const hexView = useMemo(() => buildHexView(zones, points, hexSizeMax), [zones, points, hexSizeMax]);
  // The spec depends only on data and layout, never on interaction state (highlight, selection, hover), so
  // hover does not rebuild it. Interaction state reaches the layers through the render context.
  // A SceneSpecError from live API data must not crash the page: it becomes a notice in place of the court (WR-01).
  const specResult = useMemo((): { spec: SceneSpec } | { error: SceneSpecError } => {
    try {
      return {
        spec: validateSceneSpec(
          buildNbaScene({
            view,
            zones,
            prepared,
            hex: { bins: hexView.bins, nmax: hexView.nmax },
            linesFor: (shape, zone, small) => labelLines(shape, zone, tier, small),
          }),
        ),
      };
    } catch (e) {
      if (e instanceof SceneSpecError) return { error: e };
      throw e;
    }
  }, [view, zones, prepared, hexView, tier]);
  // A sticky tap selection wins over row focus and hover, but focusing a row clears it, so the most recent
  // interaction wins. The sticky selection IS the shared pin (single source of truth, WR-02), so outside taps,
  // keyboard Enter/Space, Escape and the tooltip all agree with the readout and outline. Cleared on view change.
  const [focusKey, setFocusKey] = useState<string | null>(null);
  const [hoverKey, setHoverKey] = useState<string | null>(null);
  // Reset on view change during render (React's "adjust state when a prop changes" pattern) instead of in an
  // effect, so no frame renders a stale selection. Not a `key` remount: the measured wrapper must survive (WR-01).
  const selection = usePlotSelection();
  const usesSelection = view === 'zones' || view === 'hex';
  const selectedKey = usesSelection ? selection.pinnedKey : null;
  const [seenView, setSeenView] = useState(view);
  if (seenView !== view) {
    setSeenView(view);
    selection.clear();
    setFocusKey(null);
    setHoverKey(null);
  }
  const activeKey = selectedKey ?? focusKey ?? hoverKey;
  const activeRow = hexView.rows.find((r) => r.key === activeKey) ?? null;

  const best = bestShotZone(zones);
  const label =
    view === 'hex'
      ? `Hex shot chart, ${name}, ${season}. ` +
        (points === undefined ? 'Loading hexes. ' : `${hexView.drawn} shots in ${hexView.rows.length} hexes. `) +
        'Every hex is listed in the table below.'
      : view === 'points'
      ? `Makes and misses shot chart, ${name}, ${season}. ` +
        // Points arrive lazily: while they are pending the count is unknown, so say so instead of "0 shots".
        (points === undefined ? 'Loading makes and misses. ' : `${drawnCount} shots plotted. `) +
        'Every zone is listed in the table above.'
      : `Shot chart by zone, ${name}, ${season}. ` +
        (best ? `Best zone ${best.zone}, ${formatValue(best.pct, 'rate')}. ` : '') +
        'Every zone is listed in the table above.';

  const summaryId = `${sanitizeId(useId())}-summary`;
  // Points view text equivalent: one visible sentence plus a hidden per-zone table (never one entry per mark).
  const pointsText =
    view === 'points' && Array.isArray(points)
      ? pointsSummary({
          makes: prepared.makes.length,
          misses: prepared.misses.length,
          drawn: drawnCount,
          total: points.length,
          name,
          season,
        })
      : null;
  const zonesDrawn = zones.filter((zn) => zn.fga >= 1 && NBA_ZONE_SHAPES.some((sh) => sh.zone === zn.zone)).length;
  const bestForSummary = view === 'zones' ? best : null;
  const zonesText =
    view !== 'zones'
      ? null
      : bestForSummary
        ? summarizeRate({
            subject: name,
            metric: `best-zone FG% (${bestForSummary.zone})`,
            value: formatValue(bestForSummary.pct, 'rate'),
            n: bestForSummary.fga,
            thing: 'shots',
            season,
            league: formatValue(bestForSummary.league_pct, 'rate') || null,
          })
        : missingLine(`${name} FG%`);
  const hexText =
    view === 'hex' && points !== undefined && hexView.drawn > 0
      ? `${name}, ${season}: ${hexView.drawn} shots in ${hexView.rows.length} hexes.`
      : null;
  const summaryText = pointsText ?? zonesText ?? hexText;
  // Marks are tab stops only at 50 or fewer (shared dense rule); above that the hidden or visible table is the
  // keyboard path. The Points view never has per-mark stops.
  const markable =
    view === 'zones' ? zonesDrawn > 0 && !isDense(zonesDrawn) : view === 'hex' && hexView.bins.length > 0 && !isDense(hexView.bins.length);
  const zoneByName = new Map(zones.map((zn) => [zn.zone, zn]));
  const labelOf = (kind: 'zone' | 'hex' | 'point', key: string): string => {
    if (kind === 'zone') {
      const zn = zoneByName.get(key);
      return zn ? `${zn.zone}, ${formatValue(zn.pct, 'rate') || 'No data'} on ${zn.fga} shots` : key;
    }
    const row = hexView.rows.find((r) => r.key === key);
    return row ? `${row.area}, ${row.made} of ${row.shots} made, ${formatValue(row.fgPct, 'rate') || 'No data'}` : key;
  };
  const tipKey = selection.activeKey;
  let tipTitle: string | null = null;
  let tipLines: string[] = [];
  if (usesSelection && tipKey !== null) {
    if (view === 'zones') {
      const zn = zoneByName.get(tipKey);
      if (zn) {
        tipTitle = zn.zone;
        tipLines = [`FG% ${formatValue(zn.pct, 'rate') || 'No data'}`, `${zn.fgm} of ${zn.fga} made`];
        if (zn.fga < NBA_SMALL_SAMPLE) tipLines.push(smallSampleLine(zn.fga, 'shots'));
      }
    } else {
      const row = hexView.rows.find((r) => r.key === tipKey);
      if (row) {
        tipTitle = row.area;
        tipLines = [`${row.made} of ${row.shots} made, ${formatValue(row.fgPct, 'rate') || 'No data'}`, hexValueLine(row)];
        if (row.small) tipLines.push(smallSampleLine(row.shots, 'shots'));
      }
    }
  }

  const showZeroPoints = view !== 'zones' && Array.isArray(points) && drawnCount === 0;

  const isHex = view === 'hex';
  const slots = 'spec' in specResult ? renderScene(specResult.spec, {
    highlightKey: highlightKey ?? null,
    onHighlight,
    selectedKey,
    activeKey,
    onHover: setHoverKey,
    selection: usesSelection ? selection : undefined,
    labelOf,
    labelUnits,
    renderLegend: (variant, nmax) => <NbaShotLegend view={variant} nmax={nmax} />,
  }) : null;
  const externalAndStatus = (
    <>
      {summaryText ? (
        <p className="viz-comparison-caption" id={summaryId}>
          {summaryText}
        </p>
      ) : null}
      {view === 'points' && pointsText ? (
        <table className="ax-sr-only">
          <caption className="ax-sr-only">{`Shots by zone, ${name}, ${season}`}</caption>
          <thead>
            <tr>
              <th scope="col">Zone</th>
              <th scope="col">Makes</th>
              <th scope="col">Attempts</th>
              <th scope="col">FG%</th>
            </tr>
          </thead>
          <tbody>
            {zoneTableRows(zones).map((r) => (
              <tr key={r.zone}>
                <th scope="row">{r.zone}</th>
                <td>{r.makes}</td>
                <td>{r.attempts}</td>
                <td>{r.fg}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {slots?.external}
      {showZeroPoints ? <p role="status">No makes or misses to plot for this season.</p> : null}
    </>
  );

  // One root and one measured wrapper (first child, same element type) for every view. A view switch
  // must not remount the measured element, or useMeasuredWidth keeps observing a detached node and the
  // Zones label tiers stop reacting to resize (WR-01).
  return (
    <div
      ref={selection.rootProps.ref}
      className={isHex ? 'axn-hex__chart viz-figure' : 'viz-figure'}
      onKeyDown={(e) => {
        selection.rootProps.onKeyDown(e);
        if (e.key === 'Escape') {
          onHighlight?.(null);
        }
      }}
    >
      {/* Name: role="img" when no mark is a tab stop (Points, Hex above 50 bins, empty); role="group" when marks
          are focusable buttons, since an img role would hide them. The tables are the other keyboard path. */}
      <div
        ref={wrapRef}
        className="axn-court"
        role={slots ? (markable ? 'group' : 'img') : undefined}
        aria-label={slots ? label : undefined}
        aria-describedby={slots && summaryText ? summaryId : undefined}
        onClick={(e) => {
          // A tap on a mark toggles through its own handler; a tap on the court background clears.
          if (!(e.target as Element).closest('[data-mark-key]')) {
            selection.clear();
          }
        }}
      >
        {slots ? (
          <BasketballCourt
            title={label}
            description={label}
            decorative={!markable}
            interactive={markable}
            underlay={slots.underlay}
          >
            {slots.content}
          </BasketballCourt>
        ) : (
          <p role="status">Chart unavailable for this selection.</p>
        )}
        {usesSelection ? <PlotTooltip selection={selection} title={tipTitle} lines={tipLines} /> : null}
      </div>
      {isHex ? (
        <>
          <div className="axn-hex__readout" aria-live="polite" aria-atomic="true">
            {activeRow ? (
              readoutFor(activeRow).map((line, i) => (
                <p key={i} className={i === 0 ? 'axn-hex__readout-value' : undefined}>
                  {line}
                </p>
              ))
            ) : (
              <p>{HEX_PROMPT}</p>
            )}
          </div>
          {externalAndStatus}
          <div className="ax-table-wrap">
            <table className="ax-table axn-hex__table">
              <caption className="ax-sr-only">{`Shooting by hex, ${name}, ${season}`}</caption>
              <thead>
                <tr>
                  <th scope="col">Area</th>
                  <th scope="col">Shots</th>
                  <th scope="col">FG%</th>
                  <th scope="col">League (zone)</th>
                  <th scope="col">vs league (zone)</th>
                </tr>
              </thead>
              <tbody>
                {hexView.rows.map((r) => (
                  <tr
                    key={r.key}
                    tabIndex={0}
                    className={activeKey === r.key ? 'is-highlighted' : undefined}
                    onFocus={() => {
                      // The most recent interaction wins: focusing a row drops any sticky tap selection.
                      selection.clear();
                      setFocusKey(r.key);
                    }}
                    onBlur={() => setFocusKey((k) => (k === r.key ? null : k))}
                    onClick={() => selection.toggle(r.key)}
                  >
                    <th scope="row">{r.area}</th>
                    <td>
                      {r.shots}
                      {r.small ? ' Small sample' : ''}
                    </td>
                    <td className={'ax-td--value' + (r.small ? ' axn-hex__small' : '')}>{formatValue(r.fgPct, 'rate')}</td>
                    <td>{r.leaguePct === null ? '—' : formatValue(r.leaguePct, 'rate')}</td>
                    <td>{formatPts(r.deltaPts) ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        externalAndStatus
      )}
    </div>
  );
}
