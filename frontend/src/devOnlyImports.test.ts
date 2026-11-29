import { describe, it, expect } from 'vitest';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

// String path (not URL): the jsdom environment replaces the global URL class, which node:fs rejects.
const SRC = dirname(fileURLToPath(import.meta.url));

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}

const rel = (f: string) => relative(SRC, f).split('\\').join('/');
const isTest = (f: string) => /\.test\.tsx?$/.test(f);
const sources = walk(SRC).filter((f) => /\.tsx?$/.test(f) && !isTest(f)).map((f) => ({ path: rel(f), text: readFileSync(f, 'utf8') }));
const outside = sources.filter((s) => !s.path.startsWith('pages/dev/'));

describe('dev-only modules stay out of production code', () => {
  it('only App.tsx imports pages/dev, and only behind the DEV guard', () => {
    const importers = outside.filter((s) => /from\s+['"][^'"]*pages\/dev|import\(\s*['"][^'"]*pages\/dev/.test(s.text));
    expect(importers.map((s) => s.path)).toEqual(['App.tsx']);
    expect(importers[0].text).toContain('import.meta.env.DEV');
    const idx = importers[0].text.indexOf('pages/dev');
    const guard = importers[0].text.lastIndexOf('import.meta.env.DEV', idx);
    expect(guard).toBeGreaterThan(-1);
    expect(idx - guard).toBeLessThan(200);
  });

  it('nothing outside pages/dev imports dev-fixtures except other dev-fixtures', () => {
    const importers = outside.filter(
      (s) => !s.path.startsWith('dev-fixtures/') && /['"][^'"]*dev-fixtures/.test(s.text),
    );
    expect(importers.map((s) => s.path)).toEqual([]);
  });

  it('the playground heading appears only under pages/dev', () => {
    const hits = outside.filter((s) => s.text.includes('Development only. Synthetic fixture.'));
    expect(hits.map((s) => s.path)).toEqual([]);
  });
});
