// Shared section wrapper for the dev playground. Every title carries the 'Synthetic fixture' badge.
import type { ReactNode } from 'react';

export function Section({ id, title, empty, children }: { id: string; title: string; empty?: boolean; children: ReactNode }) {
  return (
    <section className="viz-pg-section" data-testid={id} aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>{title} <span className="viz-badge">Synthetic fixture</span></h2>
      {empty ? <p className="viz-pg-empty">No items</p> : null}
      {children}
    </section>
  );
}
