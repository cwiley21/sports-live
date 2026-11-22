import { useEffect, useState } from 'react';
import '../../styles/Slip.css';

interface StakeInputProps {
  value: number | null;
  onChange: (n: number | null) => void;
  max?: number;
  id?: string;
  disabled?: boolean;
}

const CHIPS = [10, 25, 50, 100];

export function StakeInput({ value, onChange, max, id, disabled }: StakeInputProps) {
  const [draft, setDraft] = useState<string>(value == null ? '' : String(value));

  useEffect(() => {
    const parsed = draft === '' ? null : parseInt(draft, 10);
    if (parsed !== value) setDraft(value == null ? '' : String(value));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);

  const hasMax = typeof max === 'number' && Number.isFinite(max) && max > 0;
  const over = typeof max === 'number' && value != null && value > max;

  const handleChange = (raw: string) => {
    const digits = raw.replace(/\D/g, '');
    setDraft(digits);
    onChange(digits === '' ? null : parseInt(digits, 10));
  };

  return (
    <div className="stake-input">
      <div className="stake-input__wrap">
        <input
          id={id}
          type="text"
          inputMode="numeric"
          pattern="[0-9]*"
          className="stake-input__field"
          aria-label="Stake in points"
          value={draft}
          disabled={disabled}
          placeholder="0"
          onChange={(e) => handleChange(e.target.value)}
        />
        <span className="stake-input__suffix">pts</span>
      </div>
      <div className="stake-input__chips">
        {CHIPS.map((n) => (
          <button
            key={n}
            type="button"
            className="stake-input__chip"
            aria-pressed={value === n}
            disabled={disabled || (typeof max === 'number' && n > max)}
            onClick={() => onChange(n)}
          >
            {n}
          </button>
        ))}
        {hasMax && (
          <button
            type="button"
            className="stake-input__chip"
            aria-pressed={value === Math.floor(max as number)}
            disabled={disabled}
            onClick={() => onChange(Math.floor(max as number))}
          >
            Max
          </button>
        )}
      </div>
      <div aria-live="polite" className="stake-input__hint">
        {over ? 'Over your balance' : ''}
      </div>
    </div>
  );
}
