import { describe, it, expect } from 'vitest';
import { absenceAssertions } from '../scripts/demo-assertions.mjs';

const CLEAN_FILES = ['assets/index-abc.js', 'assets/TeamPage-def.js', 'index.html'];
const CLEAN_TEXT = 'console.log("Sports Live"); route("/scores");';

describe('absenceAssertions (negative control for check:demo)', () => {
  it('passes a clean bundle', () => {
    const r = absenceAssertions(CLEAN_FILES, CLEAN_TEXT);
    expect(r).toHaveLength(4);
    expect(r.every((a) => a.ok)).toBe(true);
  });

  it('fails when the bundle contains /dev/viz', () => {
    const r = absenceAssertions(CLEAN_FILES, `${CLEAN_TEXT} path:"/dev/viz"`);
    const failed = r.filter((a) => !a.ok);
    expect(failed.length).toBeGreaterThanOrEqual(1);
    expect(failed.some((a) => a.label.includes('/dev/viz'))).toBe(true);
  });

  it('fails when the bundle contains the fixture label or playground heading', () => {
    expect(absenceAssertions(CLEAN_FILES, `${CLEAN_TEXT} Synthetic fixture`).some((a) => !a.ok)).toBe(true);
    expect(absenceAssertions(CLEAN_FILES, 'Development only. Synthetic fixture.').filter((a) => !a.ok).length).toBeGreaterThanOrEqual(2);
  });

  it('fails when an emitted asset is named VizPlayground', () => {
    const r = absenceAssertions([...CLEAN_FILES, 'assets/VizPlayground-abc.js'], CLEAN_TEXT);
    expect(r.some((a) => !a.ok)).toBe(true);
  });
});
