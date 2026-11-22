import '../styles/skeleton.css';

/** Route-level loading placeholder (Suspense fallback / initial loads). */
export function PageSkeleton() {
  return (
    <div className="page-skeleton" aria-busy="true" aria-label="Loading">
      <div className="skeleton-block" style={{ height: 36, width: 90 }} />
      <div className="skeleton-block" style={{ height: 140 }} />
      <div className="skeleton-block" style={{ height: 36 }} />
      <div className="skeleton-block" style={{ height: 260 }} />
    </div>
  );
}
