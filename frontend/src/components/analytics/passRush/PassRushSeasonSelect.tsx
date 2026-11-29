interface Props {
  /** Selectable seasons. The caller decides the list (see ftnSeasons in passRushModel). */
  seasons: number[];
  value: number | null;
  onChange: (season: number) => void;
  id: string;
}

/** Presentational native season picker. No data access. */
export function PassRushSeasonSelect({ seasons, value, onChange, id }: Props) {
  const options = [...seasons];
  if (value != null && !options.includes(value)) options.push(value);
  options.sort((a, b) => a - b);
  return (
    <label className="ax-pr-field" htmlFor={id}>
      Season
      <select
        id={id}
        className="ax-select"
        value={value ?? ''}
        onChange={(e) => onChange(Number(e.target.value))}
      >
        {value == null ? <option value="" disabled /> : null}
        {options.map((y) => (
          <option key={y} value={y}>
            {y}
          </option>
        ))}
      </select>
    </label>
  );
}
