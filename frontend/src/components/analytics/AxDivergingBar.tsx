import type { TeamRow } from '../../api/nflAnalytics';
import { formatDelta, formatValue, rankLine, sampleLine } from './axFormat';
import type { AxBarProps } from './AxPercentBar';
import '../../styles/Analytics.css';

const Z_CLAMP = 2.5;

interface AxDivergingBarProps extends AxBarProps {
  row: TeamRow;
}

/** Shared bar geometry: half is the fill width as a percent of the track (0-50). */
export function barGeometry(row: Pick<TeamRow, 'value' | 'z' | 'direction'>): {
  half: number;
  right: boolean;
  neutral: boolean;
} {
  const neutral = row.direction === 'descriptive';
  const lower = row.direction === 'lower_better';
  const rawZ = typeof row.z === 'number' && Number.isFinite(row.z) ? row.z : 0;
  const z = Math.max(-Z_CLAMP, Math.min(Z_CLAMP, lower ? -rawZ : rawZ));
  return { half: (Math.abs(z) / Z_CLAMP) * 50, right: z >= 0, neutral };
}

/** Right is better for outcomes and higher for descriptive metrics. */
export function AxDivergingBar({ row, metricKey, highlighted, onHover, onSelect }: AxDivergingBarProps) {
  if (row.value == null) return null;
  const { half, right, neutral } = barGeometry(row);
  const delta = formatDelta(row.delta, row.format);
  const rank = rankLine(row.rank, row.rank_of, neutral ? 'highest_first' : 'best_first');
  const sample = sampleLine(row.n, row.n_unit);

  return (
    <div
      className={`ax-div${neutral ? ' ax-div--neutral' : ''}${highlighted ? ' is-highlighted' : ''}`}
      onMouseEnter={() => onHover?.(metricKey)}
      onMouseLeave={() => onHover?.(null)}
      onFocus={() => onHover?.(metricKey)}
      onBlur={() => onHover?.(null)}
      onClick={() => onSelect?.(metricKey)}
    >
      <span className="ax-div__label" title={row.label}>
        {row.label}
      </span>
      <div className="ax-div__track" aria-hidden="true">
        <div className="ax-div__center" />
        <div
          className={`ax-div__fill ${right ? 'ax-div__fill--right' : 'ax-div__fill--left'}`}
          style={{ width: `${half}%` }}
        />
      </div>
      <span className="ax-div__text">
        {formatValue(row.value, row.format)}
        {delta ? ` · ${delta} vs league` : ''}
        {rank ? ` · ${rank}` : ''}
        {sample ? ` · ${sample}` : ''}
      </span>
    </div>
  );
}

/** Axis caption row under a group header. */
export function AxDivergingCaption({ descriptive = false }: { descriptive?: boolean }) {
  return (
    <div className="ax-div__caption" aria-hidden="true">
      <span>{descriptive ? 'Lower than league' : 'Worse than league'}</span>
      <span>{descriptive ? 'Higher than league' : 'Better than league'}</span>
    </div>
  );
}
