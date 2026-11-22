import type { ReactNode } from 'react';

export interface TableWrapProps {
  children: ReactNode;
  minWidth: number;
  caption?: string;
  hint?: boolean;
}

/** Horizontal-scroll wrapper for wide admin tables. The table author puts
 *  `admin-table__sticky` on first-column cells to pin them while scrolling. */
export function TableWrap({ children, minWidth, caption, hint = true }: TableWrapProps) {
  return (
    <>
      {hint ? <p className="admin-hint">Swipe sideways to see all columns.</p> : null}
      <div className="admin-table-wrap" role="region" tabIndex={0} aria-label={caption}>
        <div style={{ minWidth }}>{children}</div>
      </div>
    </>
  );
}
