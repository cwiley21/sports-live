import type { MetricRow } from '../../api/nflAnalytics';
import { formatValue, ordinal } from './axFormat';
import '../../styles/Analytics.css';

export interface AxBarProps {
  metricKey: string;
  highlighted?: boolean;
  onHover?: (key: string | null) => void;
  onSelect?: (key: string) => void;
}

interface AxPercentBarProps extends AxBarProps {
  row: MetricRow;
}

const clampPct = (v: number | null | undefined): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? Math.max(0, Math.min(100, v)) : null;

/** Percentile bar. Positions come from the API row; nothing is recomputed here. */
export function AxPercentBar({ row, metricKey, highlighted, onHover, onSelect }: AxPercentBarProps) {
  if (row.value == null) return null;
  const pct = row.below_floor ? null : clampPct(row.percentile);
  const peer = clampPct(row.peer_avg_pct);
  const league = clampPct(row.league_avg_pct);
  const value = formatValue(row.value, row.format);

  return (
    <div
      className={`ax-pct${highlighted ? ' is-highlighted' : ''}`}
      onMouseEnter={() => onHover?.(metricKey)}
      onMouseLeave={() => onHover?.(null)}
      onFocus={() => onHover?.(metricKey)}
      onBlur={() => onHover?.(null)}
      onClick={() => onSelect?.(metricKey)}
    >
      <span className="ax-pct__label" title={row.label}>
        {row.label}
      </span>
      {pct != null ? (
        <div className="ax-pct__track" aria-hidden="true">
          <div className="ax-pct__fill" style={{ width: `${pct}%` }} />
          {peer != null ? <div className="ax-pct__tick ax-pct__tick--peer" style={{ left: `${peer}%` }} /> : null}
          {league != null ? <div className="ax-pct__tick ax-pct__tick--league" style={{ left: `${league}%` }} /> : null}
        </div>
      ) : (
        <div className="ax-pct__track ax-pct__track--empty" aria-hidden="true" />
      )}
      <span className="ax-pct__text">
        {pct != null ? `${ordinal(pct)} · ` : ''}
        {value}
      </span>
      {row.cohort_text ? <span className="ax-pct__cohort">{row.cohort_text}</span> : null}
    </div>
  );
}
