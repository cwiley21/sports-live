import { formatPropStat } from '../../utils/propLabels';

interface StatChipsProps {
  statTypes: string[];
  value: string | null;
  onChange: (statType: string | null) => void;
}

export function StatChips({ statTypes, value, onChange }: StatChipsProps) {
  return (
    <div className="stat-chips" role="group" aria-label="Filter by stat">
      <button
        type="button"
        className={`stat-chip${value === null ? ' active' : ''}`}
        aria-pressed={value === null}
        onClick={() => onChange(null)}
      >
        All
      </button>
      {statTypes.map((st) => (
        <button
          key={st}
          type="button"
          className={`stat-chip${value === st ? ' active' : ''}`}
          aria-pressed={value === st}
          onClick={() => onChange(st)}
        >
          {formatPropStat(st)}
        </button>
      ))}
    </div>
  );
}
