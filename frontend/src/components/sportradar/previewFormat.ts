export function formatValue(value: number, unit: string): string {
  switch (unit) {
    case 'pct':
      return `${(value * 100).toFixed(1)}%`;
    case 'per_game':
    case 'rating':
      return value.toFixed(1);
    case 'ratio':
    default:
      return value.toFixed(2);
  }
}

// The catalog may send either form ("games" today); map both ways so a unit is never doubled.
const PLURAL: Record<string, string> = { game: 'games', attempt: 'attempts', minute: 'minutes' };
const SINGULAR: Record<string, string> = { games: 'game', attempts: 'attempt', minutes: 'minute' };

export function formatSample(n: number | null, unit: string): string {
  if (n === null || n === undefined) return 'n/a';
  if (n === 1) return `n=1 ${SINGULAR[unit] ?? unit}`;
  return `n=${n} ${PLURAL[unit] ?? unit}`;
}
