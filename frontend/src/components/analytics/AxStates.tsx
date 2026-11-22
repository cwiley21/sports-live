import { useNavigate } from 'react-router-dom';
import '../../styles/skeleton.css';
import '../../styles/Analytics.css';

/** Loading placeholder: lower third, four tiles, three rows. */
export function AxSkeleton({ label }: { label: string }) {
  return (
    <div className="ax-root" aria-busy="true">
      <span className="ax-sr-only">{label}</span>
      <div className="skeleton-block" style={{ height: 64, marginBottom: 16 }} />
      <div className="ax-strip">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="skeleton-block" style={{ height: 96 }} />
        ))}
      </div>
      <div style={{ display: 'grid', gap: 8, marginTop: 16 }}>
        {[0, 1, 2].map((i) => (
          <div key={i} className="skeleton-block" style={{ height: 44 }} />
        ))}
      </div>
    </div>
  );
}

export function AxError({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="ax-root ax-state" role="alert">
      <p className="muted">{message}</p>
      {onRetry ? (
        <button type="button" className="back-btn" onClick={onRetry}>
          Try again
        </button>
      ) : null}
    </div>
  );
}

export function AxNotFound({ message }: { message: string }) {
  const navigate = useNavigate();
  return (
    <div className="ax-root ax-state">
      <button type="button" onClick={() => navigate(-1)} className="back-btn">
        ← Back
      </button>
      <div className="muted player-empty">{message}</div>
    </div>
  );
}
