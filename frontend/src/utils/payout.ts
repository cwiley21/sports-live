export function formatPts(n: number): string {
  return n.toLocaleString('en-US', { maximumFractionDigits: 2 });
}

/** `total` includes the stake. */
export function formatReturns(total: number, stake: number): string {
  const profit = total - stake;
  return `returns ${formatPts(total)} (${profit >= 0 ? '+' : '-'}${formatPts(Math.abs(profit))})`;
}
