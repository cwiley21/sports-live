import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const src = resolve(here, '..')
const read = (rel: string) => readFileSync(resolve(src, rel), 'utf8')

interface Block { selector: string; body: string; children: Block[] }

/** Brace-depth CSS parser: returns top-level blocks, each with nested child blocks. Skips comments. */
export function parseBlocks(input: string): Block[] {
  const css = input.replace(/\/\*[\s\S]*?\*\//g, '')
  let i = 0
  function parse(): Block[] {
    const out: Block[] = []
    let sel = ''
    while (i < css.length) {
      const c = css[i]
      if (c === '{') {
        i++
        const start = i
        const children = parse()
        const body = css.slice(start, i - 1)
        out.push({ selector: sel.trim(), body, children })
        sel = ''
      } else if (c === '}') {
        i++
        return out
      } else if (c === ';') {
        sel = ''
        i++
      } else {
        sel += c
        i++
      }
    }
    return out
  }
  return parse()
}

const splitSel = (s: string) => s.split(',').map((x) => x.trim()).filter(Boolean)
const declaresMotion = (body: string) => /(^|[;\s{])(animation|transition)(-[a-z-]+)?\s*:/.test(declsOnly(body))
const declsOnly = (body: string) => {
  // keep only text outside nested braces
  let d = 0, o = ''
  for (const ch of body) { if (ch === '{') d++; else if (ch === '}') d--; else if (d === 0) o += ch }
  return o
}
const isRM = (sel: string) => /^@media\s*\(\s*prefers-reduced-motion\s*:\s*reduce\s*\)/.test(sel)

export function reducedMotionSelectors(css: string): Set<string> {
  const set = new Set<string>()
  for (const b of parseBlocks(css)) {
    if (!isRM(b.selector)) continue
    for (const r of b.children) splitSel(r.selector).forEach((s) => set.add(s))
  }
  return set
}

/** Selectors declaring animation/transition outside @keyframes and reduced-motion blocks that are not guarded. */
export function unguardedAnimated(css: string, guarded: Set<string>): string[] {
  const bad: string[] = []
  const visit = (blocks: Block[]) => {
    for (const b of blocks) {
      if (/^@keyframes/.test(b.selector) || isRM(b.selector)) continue
      if (b.selector.startsWith('@')) { visit(b.children); continue }
      if (declaresMotion(b.body)) {
        for (const s of splitSel(b.selector)) if (!guarded.has(s)) bad.push(s)
      }
    }
  }
  visit(parseBlocks(css))
  return bad
}

describe('parser', () => {
  it('handles nested blocks', () => {
    const b = parseBlocks('@media (x) { .a { color: red } .b, .c { top: 0 } } .d { left: 0 }')
    expect(b).toHaveLength(2)
    expect(b[0].children.map((c) => c.selector)).toEqual(['.a', '.b, .c'])
  })
  it('reports unguarded animated selectors', () => {
    expect(unguardedAnimated('.x { transition: opacity 1s }', new Set())).toEqual(['.x'])
  })
  it('reports classes missing from a truncated or different reduced-motion block', () => {
    const other = '.x { animation: a 1s } @media (prefers-reduced-motion: reduce) { .y { animation: none } }'
    expect(unguardedAnimated(other, reducedMotionSelectors(other))).toEqual(['.x'])
    const trunc = '.x { animation: a 1s } @media (prefers-reduced-motion: reduce) { .x '
    expect(unguardedAnimated(trunc, reducedMotionSelectors(trunc))).toEqual(['.x'])
  })
})

describe('viz.css reduced motion', () => {
  const css = read('viz/viz.css')
  const guarded = reducedMotionSelectors(css)
  it('guards every animated selector', () => {
    expect(unguardedAnimated(css, guarded)).toEqual([])
  })
  it('names zone and tooltip explicitly', () => {
    expect(guarded.has('.viz-zone')).toBe(true)
    expect(guarded.has('.viz-tooltip')).toBe(true)
  })
  it('disables animation and transition', () => {
    const rm = parseBlocks(css).filter((b) => isRM(b.selector))
    expect(rm).toHaveLength(1)
    const body = rm[0].children.map((c) => c.body).join(' ')
    expect(body).toContain('animation: none')
    expect(body).toContain('transition: none')
  })
  it('consumer CSS animated selectors are guarded in viz.css', () => {
    const files = [
      'components/analytics/fieldViews/fieldViews.css',
      'components/analytics/fieldViews/coverage.css',
      'components/game/DriveChart.css',
    ]
    for (const f of files) expect(unguardedAnimated(read(f), guarded)).toEqual([])
  })
  it('blanket reduced-motion rules exist for ax and axn roots', () => {
    expect(reducedMotionSelectors(read('styles/Analytics.css')).has('.ax-root *')).toBe(true)
    expect(reducedMotionSelectors(read('styles/AnalyticsNba.css')).has('.axn-root *')).toBe(true)
  })
})
