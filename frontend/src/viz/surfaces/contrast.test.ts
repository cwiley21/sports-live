import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { contrastRatio, blendHex } from '../core/contrast'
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
const contrast = contrastRatio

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
/** Body of the rule whose selector list starts with the given selector (anchored at line start). */
function rule(selectorStart: string): string {
  const at = vizCss.indexOf(`\n${selectorStart}`)
  if (at < 0) throw new Error(`rule ${selectorStart} not found in viz.css`)
  const open = vizCss.indexOf('{', at)
  return vizCss.slice(open + 1, vizCss.indexOf('}', open))
}
const sharedBody = rule('.viz-field, .viz-court')
const fieldBody = rule('.viz-field, .viz-chip-football')
const f = (name: string) => token(name in SHARED ? sharedBody : fieldBody, name)
const SHARED: Record<string, true> = { '--viz-text': true, '--viz-text-halo': true, '--viz-ink': true, '--viz-white': true, '--viz-gold': true }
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

describe('contrast helper', () => {
  it('matches the UI-SPEC court ink on wood ratio and blends alpha', () => {
    expect(Math.abs(contrastRatio('#1a1208', '#e3c08d') - 10.75)).toBeLessThan(0.02)
    expect(blendHex('#ffffff', '#000000', 0.5)).toBe('#808080')
  })
})

// ---- Table-driven pairings from 24-UI-SPEC "Contrast pairings" (hex read from the CSS, never retyped). ----
type Row = { name: string; fg: string; bg: string; role: 'text' | 'mark'; spec: number }
const v = (name: string) => token(vizCss, name)
const dark = block('dark')
const light = block('light')
const wood = v('--viz-wood')
const paint = v('--viz-paint')
const ink = v('--viz-court-ink')
const line = v('--viz-court-line')
const above = v('--viz-zone-above')
const below = v('--viz-zone-below')
const aboveEdge = v('--viz-zone-above-edge')
const belowEdge = v('--viz-zone-below-edge')
const halo = v('--viz-mark-halo')
const grass = v('--viz-grass')
const dirt = v('--viz-dirt')
const szBack = v('--viz-sz-back')
const szZone = v('--viz-sz-zone')
const vText = token(sharedBody, '--viz-text')
const vHalo = token(sharedBody, '--viz-text-halo')
const vWhite = token(sharedBody, '--viz-white')
const vGold = token(sharedBody, '--viz-gold')
const vInk = token(sharedBody, '--viz-ink')
const R = (name: string, fg: string, bg: string, role: 'text' | 'mark', spec: number): Row => ({ name, fg, bg, role, spec })

const PAGE_ROWS: Row[] = [
  R('dark text-primary on bg-base', token(dark, '--text-primary'), token(dark, '--bg-base'), 'text', 15.68),
  R('dark text-primary on bg-surface', token(dark, '--text-primary'), token(dark, '--bg-surface'), 'text', 14.86),
  R('dark text-primary on bg-card', token(dark, '--text-primary'), token(dark, '--bg-card'), 'text', 14.86),
  R('light text-primary on bg-base', token(light, '--text-primary'), token(light, '--bg-base'), 'text', 16.97),
  R('light text-primary on bg-surface', token(light, '--text-primary'), token(light, '--bg-surface'), 'text', 17.72),
  R('light text-primary on bg-card', token(light, '--text-primary'), token(light, '--bg-card'), 'text', 17.72),
  R('dark accent-blue on bg-base', token(dark, '--accent-blue'), token(dark, '--bg-base'), 'mark', 9.29),
  R('light accent-blue on bg-base', token(light, '--accent-blue'), token(light, '--bg-base'), 'mark', 5.68),
  R('court-line on light page bg-base', line, token(light, '--bg-base'), 'mark', 13.13),
  R('wood on dark bg-base', wood, token(dark, '--bg-base'), 'mark', 11.55),
]

const aFills = [0.12, 0.67].flatMap((a) => [
  { tag: `above ${a} on wood`, hex: blendHex(above, wood, a) },
  { tag: `above ${a} on paint`, hex: blendHex(above, paint, a) },
  { tag: `below ${a} on wood`, hex: blendHex(below, wood, a) },
  { tag: `below ${a} on paint`, hex: blendHex(below, paint, a) },
])
const fill = (tag: string) => aFills.find((x) => x.tag === tag)!.hex
const COURT_TEXT_ROWS: Row[] = [
  R('ink on wood', ink, wood, 'text', 10.75),
  R('ink on paint', ink, paint, 'text', 6.42),
  R('ink on halo', ink, v('--viz-court-halo'), 'text', 15.15),
  R('ink on above 0.12 wood', ink, fill('above 0.12 on wood'), 'text', 10.0),
  R('ink on above 0.67 wood', ink, fill('above 0.67 on wood'), 'text', 7.14),
  R('ink on above 0.12 paint', ink, fill('above 0.12 on paint'), 'text', 6.26),
  R('ink on above 0.67 paint', ink, fill('above 0.67 on paint'), 'text', 5.9),
  R('ink on below 0.12 wood', ink, fill('below 0.12 on wood'), 'text', 9.87),
  R('ink on below 0.67 wood', ink, fill('below 0.67 on wood'), 'text', 6.54),
  R('ink on below 0.12 paint', ink, fill('below 0.12 on paint'), 'text', 6.23),
  R('ink on below 0.67 paint', ink, fill('below 0.67 on paint'), 'text', 5.49),
]

const COURT_MARK_ROWS: Row[] = [
  R('court-line on wood', line, wood, 'mark', 7.96),
  R('court-line on paint', line, paint, 'mark', 4.75),
  R('court-line on above 0.67 wood', line, fill('above 0.67 on wood'), 'mark', 5.29),
  R('court-line on above 0.67 paint', line, fill('above 0.67 on paint'), 'mark', 4.37),
  R('court-line on below 0.67 wood', line, fill('below 0.67 on wood'), 'mark', 4.84),
  R('court-line on below 0.67 paint', line, fill('below 0.67 on paint'), 'mark', 4.07),
  R('above-edge on wood', aboveEdge, wood, 'mark', 7.33),
  R('above-edge on paint', aboveEdge, paint, 'mark', 4.38),
  R('below-edge on wood', belowEdge, wood, 'mark', 6.85),
  R('below-edge on paint', belowEdge, paint, 'mark', 4.09),
  R('make on wood', v('--viz-make'), wood, 'mark', 7.33),
  R('make on paint', v('--viz-make'), paint, 'mark', 4.38),
  R('miss on wood', v('--viz-miss'), wood, 'mark', 6.85),
  R('miss on paint', v('--viz-miss'), paint, 'mark', 4.09),
  R('make on mark-halo', v('--viz-make'), halo, 'mark', 11.92),
  R('miss on mark-halo', v('--viz-miss'), halo, 'mark', 11.14),
  R('ink outline on wood', ink, wood, 'mark', 10.75),
  R('ink outline on paint', ink, paint, 'mark', 6.42),
]

const BASEBALL_ROWS: Row[] = [
  R('text on grass', vText, grass, 'text', 5.88),
  R('text on dirt', vText, dirt, 'text', 5.25),
  R('text on text-halo', vText, vHalo, 'text', 17.31),
  R('text on sz-back', vText, szBack, 'text', 6.91),
  R('text on sz-zone', vText, szZone, 'text', 5.32),
  R('white on grass', vWhite, grass, 'mark', 6.43),
  R('white on dirt', vWhite, dirt, 'mark', 5.74),
  R('white on sz-back', vWhite, szBack, 'mark', 7.56),
  R('white on sz-zone', vWhite, szZone, 'mark', 5.81),
  R('gold on grass', vGold, grass, 'mark', 4.56),
  R('gold on dirt', vGold, dirt, 'mark', 4.07),
  R('gold on sz-back', vGold, szBack, 'mark', 5.36),
  R('gold on sz-zone', vGold, szZone, 'mark', 4.12),
  R('ink on white halo', vInk, vWhite, 'mark', 18.93),
  R('white halo on grass', vWhite, grass, 'mark', 6.43),
  R('white halo on dirt', vWhite, dirt, 'mark', 5.74),
  R('white halo on sz-back', vWhite, szBack, 'mark', 7.56),
]

describe('UI-SPEC contrast pairings (table driven)', () => {
  it('row counts match the UI-SPEC tables (56 pairings)', () => {
    expect(PAGE_ROWS).toHaveLength(10)
    expect(COURT_TEXT_ROWS).toHaveLength(11)
    expect(COURT_MARK_ROWS).toHaveLength(18)
    expect(BASEBALL_ROWS).toHaveLength(17)
    expect(PAGE_ROWS.length + COURT_TEXT_ROWS.length + COURT_MARK_ROWS.length + BASEBALL_ROWS.length).toBe(56)
  })
  const all: [string, Row][] = [
    ...PAGE_ROWS.map((r): [string, Row] => ['page', r]),
    ...COURT_TEXT_ROWS.map((r): [string, Row] => ['court text', r]),
    ...COURT_MARK_ROWS.map((r): [string, Row] => ['court mark', r]),
    ...BASEBALL_ROWS.map((r): [string, Row] => ['baseball', r]),
  ]
  it.each(all)('%s: %o', (_g, row) => {
    const ratio = contrast(row.fg, row.bg)
    expect(ratio).toBeGreaterThanOrEqual(row.role === 'text' ? 4.5 : 3)
    expect(Math.abs(ratio - row.spec)).toBeLessThan(0.02)
  })
  it('spot checks', () => {
    expect(Math.abs(contrast(line, wood) - 7.96)).toBeLessThan(0.02)
    expect(Math.abs(contrast(ink, wood) - 10.75)).toBeLessThan(0.02)
    expect(Math.abs(contrast(vWhite, grass) - 6.43)).toBeLessThan(0.02)
  })
})

describe('surface token groups are theme independent', () => {
  it('are not redefined under either data-theme block or any theme-scoped viz.css rule', () => {
    const re = /--viz-(wood|paint|grass|dirt|sz-)/
    for (const theme of ['light', 'dark'] as const) expect(block(theme)).not.toMatch(re)
    expect(vizCss).not.toMatch(/data-theme/)
    for (const t of ['--viz-wood', '--viz-paint', '--viz-grass', '--viz-dirt', '--viz-sz-back', '--viz-sz-zone']) {
      expect((vizCss.match(new RegExp(`${t}:\\s*#`, 'g')) ?? []).length).toBe(1)
    }
  })
  it('legend items use the 4px gap token', () => {
    expect(vizCss).toMatch(/\.viz-legend-item\s*\{[^}]*gap:\s*var\(--space-xs\)/)
  })
})

describe('field-view tokens (phase 25)', () => {
  const fv = (n: string) => token(fieldBody, n)
  const turf = fv('--viz-turf')
  const FV = ['--viz-above-league', '--viz-below-league', '--viz-result-other', '--viz-zone-neutral']
  it('ink on filled cells and marks is >= 4.5', () => {
    for (const bg of [above, below, fv('--viz-zone-neutral'), vWhite, vGold, fv('--viz-alert'), fv('--viz-los'), fv('--viz-result-other')]) {
      expect(contrast(vInk, bg)).toBeGreaterThanOrEqual(4.5)
    }
  })
  it('league colors, result-other and line against turf are >= 3; text on turf >= 4.5', () => {
    for (const n of ['--viz-above-league', '--viz-below-league', '--viz-result-other', '--viz-line']) {
      expect(contrast(fv(n), turf)).toBeGreaterThanOrEqual(3)
    }
    expect(contrast(vText, turf)).toBeGreaterThanOrEqual(4.5)
  })
  it('tokens are defined in .viz-field and never under a data-theme', () => {
    expect(fv('--viz-above-league')).toBe('#4fc3f7')
    expect(fv('--viz-below-league')).toBe('#ffab9f')
    expect(fv('--viz-result-other')).toBe('#c9d3c4')
    expect(fv('--viz-zone-neutral')).toBe('#f5f5f0')
    for (const n of FV) {
      expect(vizCss.split(`${n}: #`).length - 1).toBe(1)
      for (const theme of ['light', 'dark'] as const) expect(block(theme)).not.toContain(n)
    }
    expect(vizCss).not.toMatch(/data-theme/)
  })
})

describe('zone tint (phase 25.1)', () => {
  const m = fieldBody.match(/--viz-zone-tint:\s*rgba\(\s*(\d+),\s*(\d+),\s*(\d+),\s*([0-9.]+)\s*\)/)
  const hex = (n: string) => Number(n).toString(16).padStart(2, '0')
  const base = m ? `#${hex(m[1])}${hex(m[2])}${hex(m[3])}` : ''
  const alpha = m ? Number(m[4]) : NaN
  const turf = token(fieldBody, '--viz-turf')
  const tinted = m ? blendHex(base, turf, alpha) : ''
  it('is defined exactly once, inside the field token rule', () => {
    expect(m).not.toBeNull()
    expect(vizCss.split('--viz-zone-tint:').length - 1).toBe(1)
  })
  it('blends over turf to #3f763e', () => {
    expect(tinted.toLowerCase()).toBe('#3f763e')
  })
  it('text and outline contrast on the tint', () => {
    const t = contrast(token(sharedBody, '--viz-text'), tinted)
    const l = contrast(token(fieldBody, '--viz-line'), tinted)
    expect(t).toBeGreaterThanOrEqual(4.5)
    expect(l).toBeGreaterThanOrEqual(3)
    expect(Math.abs(t - 4.96)).toBeLessThan(0.02)
    expect(Math.abs(l - 4.96)).toBeLessThan(0.02)
  })
  it('line on plain turf (man lines) is about 5.88', () => {
    expect(Math.abs(contrast(token(fieldBody, '--viz-line'), turf) - 5.88)).toBeLessThan(0.02)
  })
  it('is not referenced under a data-theme', () => {
    expect(css).not.toContain('--viz-zone-tint')
    expect(vizCss).not.toMatch(/data-theme/)
  })
})

describe('hex token (phase 26)', () => {
  const hex = v('--viz-hex')
  it('is #4a3520 with the spec contrast on wood and paint', () => {
    expect(hex.toLowerCase()).toBe('#4a3520')
    expect(Math.abs(contrast(hex, wood) - 6.69)).toBeLessThan(0.01)
    expect(Math.abs(contrast(hex, paint) - 4.0)).toBeLessThan(0.01)
  })
  it('is defined once and never under a data-theme', () => {
    expect((vizCss.match(/^\s*--viz-hex:/gm) ?? []).length).toBe(1)
    for (const theme of ['light', 'dark'] as const) expect(block(theme)).not.toContain('--viz-hex')
    expect(css).not.toContain('--viz-hex')
    expect(vizCss).not.toMatch(/data-theme/)
  })
})

describe('density tokens (phase 26)', () => {
  const alphas = [0.08, 0.16, 0.28, 0.42, 0.6]
  const overWood = [1.16, 1.37, 1.77, 2.47, 3.97]
  const overPaint = [1.14, 1.32, 1.65, 2.17, 3.15]
  const parsed = [1, 2, 3, 4, 5].map((i) => {
    const m = vizCss.match(new RegExp(`--viz-density-${i}:\\s*rgba\\(\\s*(\\d+),\\s*(\\d+),\\s*(\\d+),\\s*([0-9.]+)\\s*\\)`))
    if (!m) throw new Error(`--viz-density-${i} not found`)
    const hx = (n: string) => Number(n).toString(16).padStart(2, '0')
    return { base: `#${hx(m[1])}${hx(m[2])}${hx(m[3])}`, a: Number(m[4]) }
  })
  it('are the court ink at the five spec alphas', () => {
    parsed.forEach((p, i) => {
      expect(p.base).toBe(ink.toLowerCase())
      expect(p.a).toBe(alphas[i])
    })
  })
  it('alpha steps over wood and paint match the UI-SPEC ratios within 0.02 (hex-rounded blend: 3.139 vs spec 3.15 on paint)', () => {
    parsed.forEach((p, i) => {
      expect(Math.abs(contrast(blendHex(p.base, wood, p.a), wood) - overWood[i])).toBeLessThan(0.02)
      expect(Math.abs(contrast(blendHex(p.base, paint, p.a), paint) - overPaint[i])).toBeLessThan(0.02)
    })
  })
  it('are defined once and never under a data-theme', () => {
    for (let i = 1; i <= 5; i++) {
      expect((vizCss.match(new RegExp(`--viz-density-${i}:`, 'g')) ?? []).length).toBe(1)
      for (const theme of ['light', 'dark'] as const) expect(block(theme)).not.toContain(`--viz-density-${i}`)
    }
    expect(css).not.toContain('--viz-density-')
    expect(vizCss).not.toMatch(/data-theme/)
  })
})
