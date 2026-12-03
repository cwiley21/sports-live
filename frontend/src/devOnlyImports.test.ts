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

describe('density and benchmark code stays out of production', () => {
  const importsOf = (re: RegExp) =>
    outside
      .filter((s) => !s.path.startsWith('viz/plots/'))
      .filter((s) => re.test(s.text))
      .map((s) => s.path)
  it('nothing outside pages/dev imports plots/density or plots/DensityPlot (except within viz/plots)', () => {
    expect(importsOf(/from\s+['"][^'"]*plots\/(density|DensityPlot)['"]|import\(\s*['"][^'"]*plots\/(density|DensityPlot)['"]/)).toEqual([])
  })
  it('only DensityPlot imports ./density inside viz/plots', () => {
    const inPlots = outside.filter(
      (s) => s.path.startsWith('viz/plots/') && /from\s+['"]\.\/(density|DensityPlot)['"]/.test(s.text),
    )
    expect(inPlots.map((s) => s.path)).toEqual(['viz/plots/DensityPlot.tsx'])
  })
  it('nothing outside pages/dev imports d3-contour or benchmark fixtures', () => {
    const hits = outside.filter((s) => {
      if (s.path === 'viz/plots/density.ts') return false
      return /from\s+['"]d3-contour['"]/.test(s.text) || /from\s+['"][^'"]*benchmarkFixtures['"]/.test(s.text)
    })
    expect(hits.map((s) => s.path)).toEqual([])
  })
  it('viz/index.ts does not export density code', () => {
    const idx = sources.find((s) => s.path === 'viz/index.ts')!
    expect(idx.text.split('\n').filter((l) => !l.trim().startsWith('//')).join('\n')).not.toMatch(/density|DensityPlot/i)
  })
  it('only pages/dev imports devSceneRegistry', () => {
    const hits = outside.filter((s) => /from\s+['"][^'"]*devSceneRegistry['"]|import\(\s*['"][^'"]*devSceneRegistry['"]/.test(s.text))
    expect(hits.map((s) => s.path)).toEqual([])
  })
  it('the production registry files have no density or d3-contour import', () => {
    const files = ['viz/core/sceneSpec.ts', 'viz/plots/sceneRegistry.tsx', 'viz/presets/nbaShotScene.ts']
    for (const f of files) {
      const src = sources.find((s) => s.path === f)
      expect(src, f).toBeDefined()
      expect(src!.text, f).not.toMatch(/from\s+['"][^'"]*(plots\/density|plots\/DensityPlot|\.\/density|\.\/DensityPlot|d3-contour)['"]/)
    }
  })
})
