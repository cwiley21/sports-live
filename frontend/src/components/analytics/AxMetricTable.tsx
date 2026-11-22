import { Fragment } from 'react';
import type { MetricRow, TeamRow } from '../../api/nflAnalytics';
import { formatValue, ordinal, rankLine, sampleLine } from './axFormat';
import { AxMetricInfo } from './AxMetricInfo';
import { AxPinButton, MAX_PINS } from './AxPinButton';
import '../../styles/Analytics.css';

export type AxRow = MetricRow | TeamRow;
export interface AxTableGroup {
  id: string;
  title: string;
  rows: AxRow[];
}

interface AxMetricTableProps {
  groups: AxTableGroup[];
  variant: 'player' | 'team';
  highlightKey?: string | null;
  onHighlight?: (key: string | null) => void;
  onSelect?: (key: string) => void;
  pinned?: string[];
  canPin?: boolean;
  onTogglePin?: (key: string) => void;
  /** Position label for the peer column, e.g. `QB`. */
  peerLabel?: string;
}

const isPlayerRow = (r: AxRow): r is MetricRow => 'percentile' in r;

/** The UI trusts the API status only; it never compares timestamps. */
const usable = (r: AxRow) => r.status === 'usable' && r.value != null;

export function AxMetricTable({
  groups,
  variant,
  highlightKey,
  onHighlight,
  onSelect,
  pinned = [],
  canPin = false,
  onTogglePin,
  peerLabel = 'Position',
}: AxMetricTableProps) {
  const shown = groups
    .map((g) => ({ ...g, rows: g.rows.filter(usable) }))
    .filter((g) => g.rows.length > 0);
  if (shown.length === 0) return null;

  const pinSet = new Set(pinned);
  const pinnedRows = pinned
    .map((k) => shown.flatMap((g) => g.rows).find((r) => r.key === k))
    .filter((r): r is AxRow => !!r);
  const display: AxTableGroup[] = [
    ...(pinnedRows.length ? [{ id: 'pinned', title: 'Pinned', rows: pinnedRows }] : []),
    ...shown.map((g) => ({ ...g, rows: g.rows.filter((r) => !pinSet.has(r.key)) })).filter((g) => g.rows.length > 0),
  ];

  const allRows = shown.flatMap((g) => g.rows);
  const showLeague =
    variant === 'team' || allRows.some((r) => isPlayerRow(r) && r.league_avg != null);
  const atLimit = pinned.length >= MAX_PINS;
  const cols = variant === 'player' ? 5 + (showLeague ? 1 : 0) : 5;

  const cells = (r: AxRow) => {
    const sample = sampleLine(r.n, r.n_unit);
    if (variant === 'team') {
      const t = r as TeamRow;
      return (
        <>
          <td className="ax-td--value">{formatValue(t.value, t.format)}</td>
          <td>{sample}</td>
          <td>{formatValue(t.league_avg, t.format)}</td>
          <td>{rankLine(t.rank, t.rank_of, (t as { rank_order?: 'best_first' | 'highest_first' }).rank_order)}</td>
        </>
      );
    }
    const p = r as MetricRow;
    return (
      <>
        <td className="ax-td--value">{formatValue(p.value, p.format)}</td>
        <td>{sample}</td>
        <td>{formatValue(p.peer_avg, p.format)}</td>
        {showLeague ? <td>{formatValue(p.league_avg, p.format)}</td> : null}
        <td>
          {p.below_floor
            ? p.cohort_text || `Below ${p.cohort_floor ?? ''} ${p.n_unit ?? ''} for a percentile`.replace(/\s+/g, ' ')
            : p.percentile != null
              ? ordinal(p.percentile)
              : ''}
        </td>
      </>
    );
  };

  return (
    <div className="ax-table-wrap">
      <p className="ax-note ax-swipe">Swipe sideways to see all columns.</p>
      <table className="ax-table">
        <thead>
          <tr>
            <th scope="col">Metric</th>
            <th scope="col">Value</th>
            <th scope="col">Sample</th>
            {variant === 'player' ? <th scope="col">{peerLabel} avg</th> : null}
            {showLeague ? <th scope="col">League avg</th> : null}
            <th scope="col">{variant === 'player' ? 'Percentile' : 'Rank'}</th>
          </tr>
        </thead>
        <tbody>
          {display.map((g) => (
            <Fragment key={g.id}>
              <tr className="ax-table__group">
                <th scope="colgroup" colSpan={cols}>
                  {g.title}
                </th>
              </tr>
              {g.rows.map((r) => (
                <tr
                  key={`${g.id}:${r.key}`}
                  className={highlightKey === r.key ? 'is-highlighted' : undefined}
                  onMouseEnter={() => onHighlight?.(r.key)}
                  onMouseLeave={() => onHighlight?.(null)}
                  onClick={() => onSelect?.(r.key)}
                >
                  <th scope="row" className="ax-table__metric">
                    <AxPinButton
                      metricKey={r.key}
                      label={r.label}
                      pinned={pinSet.has(r.key)}
                      atLimit={atLimit}
                      canPin={canPin}
                      onToggle={(k) => onTogglePin?.(k)}
                    />
                    <span className="ax-table__label" title={r.label}>
                      {r.label}
                    </span>
                    <AxMetricInfo row={r} />
                  </th>
                  {cells(r)}
                </tr>
              ))}
            </Fragment>
          ))}
        </tbody>
      </table>
      {canPin && atLimit ? <p className="ax-note">Unpin a stat to pin another.</p> : null}
    </div>
  );
}
