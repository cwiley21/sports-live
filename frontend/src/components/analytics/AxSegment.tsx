import '../../styles/Analytics.css';

export interface AxSegmentOption {
  id: string;
  label: string;
}

interface AxSegmentProps {
  /** Accessible name of the group, e.g. "Side". */
  label: string;
  options: AxSegmentOption[];
  value: string;
  onChange: (id: string) => void;
  disabled?: boolean;
}

/** Offense/Defense style segmented toggle; reuses the .ax-toggle look. */
export function AxSegment({ label, options, value, onChange, disabled = false }: AxSegmentProps) {
  return (
    <div
      className={`ax-toggle ax-seg${disabled ? ' is-disabled' : ''}`}
      role="group"
      aria-label={label}
      aria-disabled={disabled ? 'true' : undefined}
    >
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          className="ax-toggle__btn"
          aria-pressed={value === o.id}
          onClick={() => {
            if (!disabled) onChange(o.id);
          }}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
