import { describe, it, expect } from 'vitest';
import { formatPts } from './nbaFormat';

describe('formatPts (percentage points, never multiplied)', () => {
  it('prints glyph, ASCII sign and one decimal', () => {
    expect(formatPts(3.1)).toBe('▲ +3.1 pts');
    expect(formatPts(-2.3)).toBe('▼ -2.3 pts');
  });
  it('level and missing', () => {
    expect(formatPts(0.04)).toBe('0.0 pts, level with league');
    expect(formatPts(-0.04)).toBe('0.0 pts, level with league');
    expect(formatPts(null)).toBeNull();
    expect(formatPts(Number.NaN)).toBeNull();
  });
});
