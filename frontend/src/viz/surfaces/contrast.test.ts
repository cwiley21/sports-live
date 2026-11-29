import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
// Resolved from this module, not the process cwd. (CSS ?raw is stubbed empty under vitest.)
// A string path is used because the jsdom environment replaces the global URL class,
// which node:fs rejects.
const here = dirname(fileURLToPath(import.meta.url))
const css: string = readFileSync(resolve(here, '../../App.css'), 'utf8')

/** Body of the `:root[data-theme='<theme>'] { ... }` rule (anchored, so comments or other selectors cannot match). */
function block(theme: 'dark' | 'light'): string {
  const m = new RegExp(`:root\\[data-theme=['"]${theme}['"]\\]\\s*\\{([^}]*)\\}`).exec(css)
  if (!m) throw new Error(`:root[data-theme=${theme}] rule not found in App.css`)
  return m[1]
}
function token(blk: string, name: string): string {
  const m = blk.match(new RegExp(`${name}:\\s*(#[0-9a-fA-F]{6})`))
  if (!m) throw new Error(`token ${name} not found`)
  return m[1]
}
function lum(hex: string): number {
  const c = [1, 3, 5]
    .map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
}
function contrast(a: string, b: string): number {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

describe('yard number contrast (WCAG)', () => {
  it('dark --text-secondary on --bg-surface is >= 4.5', () => {
    const b = block('dark')
    const r = contrast(token(b, '--text-secondary'), token(b, '--bg-surface'))
    expect(r).toBeGreaterThanOrEqual(4.5)
  })
  it('light --text-secondary on --bg-surface is >= 4.5', () => {
    const b = block('light')
    const r = contrast(token(b, '--text-secondary'), token(b, '--bg-surface'))
    expect(r).toBeGreaterThanOrEqual(4.5)
  })
})

// ---- Color-accurate turf (owner decision 2026-11-28): field tokens are theme-independent. ----
const vizCss: string = readFileSync(resolve(here, '../viz.css'), 'utf8')
const fieldBody = /\.viz-field\s*\{([^}]*)\}/.exec(vizCss)?.[1] ?? ''
const f = (name: string) => token(fieldBody, name)
const RATIOS: Record<string, number> = {}

describe('field tokens (color-accurate turf, same in light and dark)', () => {
  it('defines every field token as a hex value', () => {
    for (const n of ['--viz-turf', '--viz-endzone', '--viz-line', '--viz-los', '--viz-text', '--viz-text-halo', '--viz-ink', '--viz-white', '--viz-gold', '--viz-alert']) {
      expect(f(n)).toMatch(/^#[0-9a-fA-F]{6}$/)
    }
  })
  it('field tokens are not redefined under either data-theme in App.css or viz.css', () => {
    for (const theme of ['light', 'dark'] as const) {
      expect(block(theme)).not.toMatch(/--viz-/)
    }
    expect(vizCss).not.toMatch(/data-theme/)
    // the same hex values apply in both themes: there is exactly one definition of each token
    expect((vizCss.match(/--viz-turf:\s*#/g) ?? []).length).toBe(1)
  })
  it('field label and number text on turf and end zones is >= 4.5', () => {
    for (const bg of ['--viz-turf', '--viz-endzone']) {
      const r = contrast(f('--viz-text'), f(bg))
      RATIOS[`text/${bg}`] = r
      expect(r).toBeGreaterThanOrEqual(4.5)
    }
  })
  it('yard lines, hashes and sidelines against turf are >= 3', () => {
    expect(contrast(f('--viz-line'), f('--viz-turf'))).toBeGreaterThanOrEqual(3)
  })
  it('line of scrimmage against turf is >= 3 and differs from the yard lines', () => {
    expect(contrast(f('--viz-los'), f('--viz-turf'))).toBeGreaterThanOrEqual(3)
    expect(f('--viz-los').toLowerCase()).not.toBe(f('--viz-line').toLowerCase())
  })
  it('offense circles: white fill is >= 3 against turf and the dark outline is >= 3 against the fill', () => {
    expect(contrast(f('--viz-white'), f('--viz-turf'))).toBeGreaterThanOrEqual(3)
    expect(contrast(f('--viz-ink'), f('--viz-white'))).toBeGreaterThanOrEqual(3)
  })
  it('defense crosses: the white halo is >= 3 against turf and the ink is >= 3 against the halo', () => {
    expect(contrast(f('--viz-white'), f('--viz-turf'))).toBeGreaterThanOrEqual(3)
    expect(contrast(f('--viz-ink'), f('--viz-white'))).toBeGreaterThanOrEqual(3)
  })
  it('rush arrows (white) against turf are >= 3', () => {
    expect(contrast(f('--viz-white'), f('--viz-turf'))).toBeGreaterThanOrEqual(3)
  })
  it('gold highlight against turf is >= 3, and its ink halo against gold is >= 3', () => {
    expect(contrast(f('--viz-gold'), f('--viz-turf'))).toBeGreaterThanOrEqual(3)
    expect(contrast(f('--viz-ink'), f('--viz-gold'))).toBeGreaterThanOrEqual(3)
  })
  it('alert tone against turf is >= 3', () => {
    expect(contrast(f('--viz-alert'), f('--viz-turf'))).toBeGreaterThanOrEqual(3)
  })
  it('annotation text halo (ink) against the text is >= 4.5', () => {
    expect(contrast(f('--viz-text'), f('--viz-text-halo'))).toBeGreaterThanOrEqual(4.5)
  })
  it('legend swatches reuse the field tokens (viz-field scope)', () => {
    expect(vizCss).toMatch(/\.viz-legend-swatch\s*\{[^}]*var\(--viz-turf\)/)
  })
})
