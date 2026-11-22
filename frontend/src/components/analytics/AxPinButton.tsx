import '../../styles/Analytics.css';

export const MAX_PINS = 8;

interface AxPinButtonProps {
  metricKey: string;
  label: string;
  pinned: boolean;
  /** True when 8 metrics are already pinned; an unpinned button is then disabled. */
  atLimit: boolean;
  /** Only signed-in users get pin controls. */
  canPin: boolean;
  onToggle: (key: string) => void;
}

export function AxPinButton({ metricKey, label, pinned, atLimit, canPin, onToggle }: AxPinButtonProps) {
  if (!canPin) return null;
  const disabled = !pinned && atLimit;
  return (
    <button
      type="button"
      className={`ax-pin${pinned ? ' is-pinned' : ''}`}
      aria-pressed={pinned}
      aria-label={`${pinned ? 'Unpin' : 'Pin'} ${label}`}
      disabled={disabled}
      title={disabled ? 'Unpin a stat to pin another.' : undefined}
      onClick={(e) => {
        e.stopPropagation(); // the table row's click selects/locks the highlight; pinning must not
        onToggle(metricKey);
      }}
    >
      <span aria-hidden="true">{pinned ? '★' : '☆'}</span>
    </button>
  );
}
