interface AxChipProps {
  /** Delta text such as `+0.05` (already formatted). */
  delta: string;
  /** Reference name: `QB avg`, `league`. */
  versus: string;
  /** Optional rank text such as `8th of 32`. */
  rank?: string;
}

/** Reference chip (Label role): `+0.05 vs QB avg` with optional ` · 8th of 32`. */
export function AxChip({ delta, versus, rank }: AxChipProps) {
  return (
    <span className="ax-chip">
      {delta} vs {versus}
      {rank ? ` · ${rank}` : ''}
    </span>
  );
}
