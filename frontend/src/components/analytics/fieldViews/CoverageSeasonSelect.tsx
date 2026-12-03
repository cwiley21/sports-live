import './coverage.css';

interface Props {
  id: string;
  seasons: number[];
  value: number | 'total' | null;
  onChange: (v: number | 'total') => void;
}

/** Presentational native coverage season picker: Total first, then seasons newest first. */
export function CoverageSeasonSelect({ id, seasons, value, onChange }: Props) {
  const sorted = [...seasons].sort((a, b) => b - a);
  const empty = sorted.length === 0;
  const from = empty ? null : sorted[sorted.length - 1];
  const to = empty ? null : sorted[0];
  return (
    <label className="ax-pr-field" htmlFor={id}>
      Coverage season
      <select
        id={id}
        className="ax-select"
        disabled={empty}
        value={value == null ? '' : String(value)}
        onChange={(e) => {
          const v = e.target.value;
          onChange(v === 'total' ? 'total' : Number(v));
        }}
      >
        {value == null ? <option value="" disabled /> : null}
        {empty ? null : <option value="total">{`Total ${from}-${to}`}</option>}
        {sorted.map((y) => (
          <option key={y} value={String(y)}>
            {y}
          </option>
        ))}
      </select>
    </label>
  );
}
