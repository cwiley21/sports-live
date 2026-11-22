import { useEffect } from 'react';
import type { TendencyRow } from '../../api/nflAnalytics';
import { AxDivergingCaption, barGeometry } from './AxDivergingBar';
import { AxMetricInfo } from './AxMetricInfo';
import { AxPinButton, MAX_PINS } from './AxPinButton';
import { formatValue, rankLine, sampleLine } from './axFormat';
import '../../styles/Analytics.css';

interface Props {
  rows: TendencyRow[];
  label: string;
  pinned: string[];
  canPin: boolean;
  onTogglePin: (key: string) => void;
  highlightKey: string | null;
  onHighlight: (key: string | null) => void;
  onSelect: (key: string) => void;
  showSideTag?: boolean;
  focusKey?: string | null;
  expanded?: boolean;
  onToggleExpanded?: () => void;
  onExpand?: () => void;
  phoneCap?: number;
  isPhone: boolean;
}

/** Real table semantics remain explicit when the phone layout reflows each row. */
export function AxTendencyTable({
  rows, label, pinned, canPin, onTogglePin, highlightKey, onHighlight, onSelect,
  showSideTag = false, focusKey, expanded = false, onToggleExpanded, onExpand, phoneCap = 5, isPhone,
}: Props) {
  const directional = rows.filter((r) => r.direction !== 'descriptive');
  const descriptive = rows.filter((r) => r.direction === 'descriptive');
  // Pinned rows preserve pin order while each consecutive block keeps one orientation.
  const blocks: { id: string; descriptive: boolean; rows: TendencyRow[] }[] = showSideTag
    ? rows.reduce<{ id: string; descriptive: boolean; rows: TendencyRow[] }[]>((out, row) => {
      const neutral = row.direction === 'descriptive';
      const last = out[out.length - 1];
      if (last && last.descriptive === neutral) last.rows.push(row);
      else out.push({ id: `pinned-${out.length}`, descriptive: neutral, rows: [row] });
      return out;
    }, [])
    : [{ id: 'directional', descriptive: false, rows: directional },
      { id: 'descriptive', descriptive: true, rows: descriptive }];
  const ordered = blocks.flatMap((block) => block.rows);
  const focusHidden = !!focusKey && ordered.findIndex((r) => r.key === focusKey) >= phoneCap;
  const showAll = !isPhone || expanded || focusHidden;
  useEffect(() => {
    if (isPhone && focusHidden && !expanded) (onExpand ?? onToggleExpanded)?.();
  }, [isPhone, focusHidden, expanded, onExpand, onToggleExpanded]);
  const visible = new Set((showAll ? ordered : ordered.slice(0, phoneCap)).map((r) => r.key));
  return (
    <>
      <table className="ax-table ax-table--tend" role="table" aria-label={label}>
        <thead role="rowgroup"><tr role="row">
          {['Metric', 'Value', 'League', 'Rank', 'Sample', 'vs league'].map((s) => (
            <th key={s} scope="col" role="columnheader">{s}</th>
          ))}
        </tr></thead>
        {blocks.map((block) => {
          const shown = block.rows.filter((r) => visible.has(r.key));
          if (!shown.length) return null;
          return <tbody key={block.id} role="rowgroup">
            <tr className="ax-table__group" role="row"><th scope="colgroup" colSpan={6}>
              <AxDivergingCaption descriptive={block.descriptive} />
            </th></tr>
            {shown.map((r) => {
              const geometry = barGeometry(r);
              return <tr key={r.key} role="row" id={`ax-tend-row-${r.key}`} tabIndex={-1}
                data-key={r.key} className={highlightKey === r.key ? 'is-highlighted' : undefined}
                onMouseEnter={() => onHighlight(r.key)} onMouseLeave={() => onHighlight(null)}
                onClick={() => onSelect(r.key)}>
                <th scope="row" role="rowheader" className="ax-table__metric">
                  <AxPinButton metricKey={r.key} label={r.label} pinned={pinned.includes(r.key)}
                    atLimit={pinned.length >= MAX_PINS} canPin={canPin} onToggle={onTogglePin} />
                  {showSideTag ? <span className="ax-standout__tag">{r.side === 'offense' ? 'Offense' : 'Defense'}</span> : null}
                  <span className="ax-table__label" title={r.label}>{r.label}</span>
                  {r.source === 'ftn' ? <span className="ax-standout__ftn">FTN</span> : null}
                  <AxMetricInfo row={r} />
                </th>
                <td role="cell" className="ax-td--value">{formatValue(r.value, r.format)}</td>
                <td role="cell" className="ax-td--league">{formatValue(r.league_avg, r.format)}</td>
                <td role="cell" className="ax-td--rank">{rankLine(r.rank, r.rank_of, r.rank_order)}</td>
                <td role="cell" className="ax-td--sample">{sampleLine(r.n, r.n_unit)}</td>
                <td role="cell" className="ax-td--bar">
                  <div className={`ax-div__track ax-tend-bar${geometry.neutral ? ' ax-tend-bar--neutral' : ''}`} aria-hidden="true">
                    <div className="ax-div__center" />
                    <div className={`ax-div__fill ax-div__fill--${geometry.right ? 'right' : 'left'}`} style={{ width: `${geometry.half}%` }} />
                  </div>
                </td>
              </tr>;
            })}
          </tbody>;
        })}
      </table>
      {isPhone && rows.length > phoneCap ? <button type="button" className="ax-more"
        aria-expanded={showAll} onClick={onToggleExpanded}>
        {showAll ? 'Show fewer' : `Show ${rows.length - phoneCap} more`}
      </button> : null}
    </>
  );
}
