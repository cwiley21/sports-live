import type { ReactNode } from 'react';
import type { TendencyRow } from '../../api/nflAnalytics';
import { AxChip } from './AxChip';
import { formatDelta, formatValue, rankLine, sampleLine } from './axFormat';
import '../../styles/Analytics.css';

interface AxStandoutProps {
  row: TendencyRow;
  index: number;
  sideLabel: string;
  groupLabel: string;
  onActivate: (row: TendencyRow) => void;
}

/** One "stands out" callout card; a real button so keyboard and touch work natively. */
export function AxStandout({ row, index, sideLabel, groupLabel, onActivate }: AxStandoutProps) {
  const sample = sampleLine(row.n, row.n_unit);
  return (
    <button
      type="button"
      className="ax-standout"
      aria-label={`Show ${row.label} in ${groupLabel}, ${sideLabel}`}
      style={{ ['--ax-i' as string]: index }}
      onClick={() => onActivate(row)}
    >
      <span className="ax-standout__head">
        <span className="ax-standout__tag">{sideLabel}</span>
        <span className="ax-standout__name" title={row.label}>
          {row.label}
        </span>
        {row.source === 'ftn' ? <span className="ax-standout__ftn">FTN</span> : null}
      </span>
      <span className="ax-standout__value">{formatValue(row.value, row.format)}</span>
      <span className="ax-standout__ref">
        <AxChip
          delta={formatDelta(row.delta, row.format)}
          versus="league"
          rank={rankLine(row.rank, row.rank_of, row.rank_order) || undefined}
        />
        {sample ? <span className="ax-standout__sample">{sample}</span> : null}
      </span>
    </button>
  );
}

export function AxStandoutStrip({ children }: { children: ReactNode }) {
  return <div className="ax-standouts">{children}</div>;
}
