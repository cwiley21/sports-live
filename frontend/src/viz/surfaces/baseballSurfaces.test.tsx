import { describe, it, expect, afterEach } from 'vitest'
import { render, cleanup } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { StrikeZone } from './StrikeZone'
import { BaseballDiamond } from './BaseballDiamond'
import { useFieldProjection } from '../primitives/useFieldProjection'

afterEach(cleanup)

const CAUSAL = /\b(causes|because|forces|leads to|due to)\b/i

function Probe() {
  const { project } = useFieldProjection()
  const p = project(0, 0)
  return <text data-testid="probe">{`${p.px},${p.py}`}</text>
}

describe('StrikeZone', () => {
  it('renders the labelled illustrative zone', () => {
    const { container } = render(<StrikeZone />)
    const svg = container.querySelector('svg')!
    expect(svg.getAttribute('viewBox')).toBe('0 0 350 525')
    expect(svg.getAttribute('role')).toBe('img')
    expect(container.querySelector(`#${svg.getAttribute('aria-labelledby')}`)?.textContent)
      .toBe("Strike zone, catcher's view. Illustrative fixture.")
    expect(container.querySelector(`#${svg.getAttribute('aria-describedby')}`)?.textContent)
      .toBe('Zone 17 inches wide, 1.5 to 3.5 feet above ground. Home plate below.')
    expect(container.querySelector('.viz-sz-backdrop')).not.toBeNull()
    expect(container.querySelectorAll('rect.viz-sz-zone')).toHaveLength(1)
    expect(container.querySelectorAll('.viz-sz-grid')).toHaveLength(4)
    expect(container.querySelectorAll('polygon.viz-sz-plate')).toHaveLength(1)
    expect(container.querySelector('text.viz-sz-label')?.textContent).toBe('17 in')
  })
  it('badge and note are HTML outside the svg', () => {
    const { container } = render(<StrikeZone />)
    const badge = container.querySelector('.viz-strikezone-frame > .viz-badge')!
    expect(badge.textContent).toBe('Illustrative')
    expect(container.querySelector('svg')!.contains(badge)).toBe(false)
    expect(container.querySelector('.viz-strikezone-frame')!.textContent)
      .toContain("Illustrative zone: 1.5 to 3.5 ft above ground. Plate 17 in wide. Catcher's view.")
    expect(container.querySelector('.viz-strikezone-frame')!.textContent).not.toMatch(CAUSAL)
  })
  it('default label size is 12.34px', () => {
    const { container } = render(<StrikeZone />)
    const v = parseFloat(container.querySelector('svg')!.style.getPropertyValue('--viz-label-size'))
    expect(Math.abs(v - 12.34)).toBeLessThan(0.01)
  })
  it('children reach the projection; instances use distinct ids', () => {
    const { container } = render(<div><StrikeZone><Probe /></StrikeZone><StrikeZone /></div>)
    expect(container.querySelector('[data-testid="probe"]')).not.toBeNull()
    const ids = Array.from(container.querySelectorAll('[id]')).map((e) => e.id)
    expect(new Set(ids).size).toBe(ids.length)
  })
})

describe('BaseballDiamond', () => {
  it('renders the labelled illustrative diamond', () => {
    const { container } = render(<BaseballDiamond />)
    const svg = container.querySelector('svg')!
    expect(svg.getAttribute('viewBox')).toBe('0 0 440 360')
    expect(svg.getAttribute('role')).toBe('img')
    expect(container.querySelector(`#${svg.getAttribute('aria-labelledby')}`)?.textContent)
      .toBe('Baseball diamond. Illustrative fixture.')
    expect(container.querySelector(`#${svg.getAttribute('aria-describedby')}`)?.textContent)
      .toBe('Bases 90 feet apart, home plate at the bottom, center field at the top. No park-specific outfield.')
    expect(container.querySelectorAll('rect.viz-diamond-grass')).toHaveLength(1)
    expect(container.querySelectorAll('.viz-diamond-dirt').length).toBeGreaterThan(0)
    expect(container.querySelectorAll('.viz-diamond-base')).toHaveLength(4)
    expect(container.querySelectorAll('.viz-diamond-foul')).toHaveLength(2)
    const labels = Array.from(container.querySelectorAll('.viz-diamond-label')).map((e) => e.textContent)
    expect(labels).toEqual(['1B', '2B', '3B', 'HOME'])
  })
  it('badge and note are HTML outside the svg', () => {
    const { container } = render(<BaseballDiamond />)
    const badge = container.querySelector('.viz-baseball-frame > .viz-badge')!
    expect(badge.textContent).toBe('Illustrative')
    expect(container.querySelector('svg')!.contains(badge)).toBe(false)
    const text = container.querySelector('.viz-baseball-frame')!.textContent!
    expect(text).toContain('Illustrative diamond. Bases 90 ft apart. No park-specific outfield.')
    expect(text).not.toMatch(CAUSAL)
  })
  it('default label size is 15.51px', () => {
    const { container } = render(<BaseballDiamond />)
    const v = parseFloat(container.querySelector('svg')!.style.getPropertyValue('--viz-label-size'))
    expect(Math.abs(v - 15.51)).toBeLessThan(0.01)
  })
  it('children reach the projection; instances use distinct ids', () => {
    const { container } = render(<div><BaseballDiamond><Probe /></BaseballDiamond><BaseballDiamond /></div>)
    expect(container.querySelector('[data-testid="probe"]')).not.toBeNull()
    const ids = Array.from(container.querySelectorAll('[id]')).map((e) => e.id)
    expect(new Set(ids).size).toBe(ids.length)
  })
})

describe('baseball css', () => {
  const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'viz.css'), 'utf8')
  for (const sel of ['.viz-baseball-frame', '.viz-strikezone-frame']) {
    it(`${sel} is fluid at 360px`, () => {
      const rule = css.match(new RegExp(`${sel.replace('.', '\\.')}\\s*\\{([^}]*)\\}`))![1]
      expect(rule).toContain('width: 100%')
      expect(rule).toContain('max-width')
      expect(rule).toContain('min-width: 0')
    })
  }
  it('has no overflow rules', () => {
    expect(css).not.toContain('overflow-x: hidden')
    expect(css).not.toContain('overflow: visible')
  })
})
