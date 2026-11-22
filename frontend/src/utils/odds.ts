/** Profit-only payout: wager * multiplier (stake not included). */
export function americanToWin(odds: number, wager: number): number {
  if (odds > 0) return wager * (odds / 100);
  return wager * (100 / Math.abs(odds));
}

export function formatAmerican(value?: number | null): string {
  if (value == null) return '';
  return value > 0 ? `+${value}` : `${value}`;
}
