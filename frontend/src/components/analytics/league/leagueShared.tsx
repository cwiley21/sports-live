import { AxSkeleton } from '../AxStates';

/** "6 min ago", "2 h ago", "3 d ago". Takes an epoch in ms. */
export function relativeTime(ts: number, now: number = Date.now()): string {
  const mins = Math.max(0, Math.round((now - ts) / 60000));
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} h ago`;
  return `${Math.round(hours / 24)} d ago`;
}

/** "Nov 27, 2026" from an ISO date or timestamp; '' when missing or invalid. */
export function shortDate(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

export function LeagueLoading() {
  return <AxSkeleton label="Loading league view" />;
}

/** Error block with the UI-SPEC retry wording (AxError's fixed button text does not fit). */
export function LeagueError({ message, retryLabel, onRetry }: { message: string; retryLabel: string; onRetry: () => void }) {
  return (
    <div className="ax-root ax-state" role="alert">
      <p className="muted">{message}</p>
      <button type="button" className="back-btn" onClick={onRetry}>
        {retryLabel}
      </button>
    </div>
  );
}

export function StaleBanner({ updatedAt }: { updatedAt: number }) {
  return (
    <p className="ax-note hub-status" role="status">
      Showing league data from {relativeTime(updatedAt)}. Live update failed, so this may be out of date.
    </p>
  );
}
