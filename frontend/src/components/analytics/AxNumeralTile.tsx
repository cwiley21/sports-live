import type { CSSProperties, ReactNode } from 'react';

interface AxNumeralTileProps {
  value: string;
  caption: string;
  /** Required reference chip (an `AxChip`). A tile without one is not rendered (UD-1). */
  reference?: ReactNode;
  sample?: string;
  lead?: boolean;
  /** Stagger index for the one-time entrance. */
  index?: number;
  /** Per-tile accent override (outlook away/home); sets --ax-accent. */
  accent?: string;
}

export function AxNumeralTile({ value, caption, reference, sample, lead, index = 0, accent }: AxNumeralTileProps) {
  if (!reference || !value) return null;
  const style = { '--ax-i': index, ...(accent ? { '--ax-accent': accent } : {}) } as CSSProperties;
  return (
    <div className={`ax-numeral${lead ? ' ax-numeral--lead' : ''}`} style={style}>
      <div className="ax-numeral__value">{value}</div>
      <div className="ax-numeral__caption">{caption}</div>
      {reference}
      {sample ? <div className="ax-numeral__sample">{sample}</div> : null}
    </div>
  );
}

/** Strip wrapper; labelled `Key numbers` with no visible title. Renders nothing when empty. */
export function AxNumeralStrip({ children, hasTiles = true }: { children: ReactNode; hasTiles?: boolean }) {
  if (!hasTiles) return null;
  return (
    <div className="ax-strip" role="group" aria-label="Key numbers">
      {children}
    </div>
  );
}
