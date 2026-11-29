import { describe, it, expect, afterEach } from 'vitest'
import { render, cleanup } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { ComparisonLayout, ComparisonPanel, panelLabelSize, PANEL_MARKER_R } from './ComparisonPanel'
import { FootballField } from '../surfaces/FootballField'
import { buildPassRushScene, PASS_RUSH_VIEWPORT } from '../presets/passRushTemplate'
import { renderedPx } from '../core/text'
import type { LegendEntry } from '../primitives/Legend'

afterEach(cleanup)

const legend: LegendEntry[] = [
  { label: 'Offense', shape: 'circle', tone: 'secondary' },
  { label: 'Defense', shape: 'cross', tone: 'muted' },
  { label: 'Rush', shape: 'dot', tone: 'muted' },
  { label: 'Extra rusher', shape: 'cross', tone: 'primary' },
]

const panel = (v: 'four' | 'five_plus', extra: Partial<Parameters<typeof ComparisonPanel>[0]> = {}) => (
  <ComparisonPanel
    scene={buildPassRushScene(v)}
    viewport={PASS_RUSH_VIEWPORT}
    title={v === 'four' ? '4 rushers, 7 in coverage' : '5 rushers, 6 in coverage'}
    badge="Illustrative"
    legend={legend}
    {...extra}
  />
)

const css = readFileSync(join(__dirname, '..', 'viz.css'), 'utf-8')

describe('FootballField labelSize', () => {
  const base = { title: 'F', description: 'd' }
  it('uses labelSize when given, else the derived size', () => {
    const a = render(<FootballField {...base} labelSize={18.8} />).container.querySelector('svg')!
    expect(a.style.getPropertyValue('--viz-label-size')).toBe('18.8px')
    cleanup()
    const b = render(<FootballField {...base} />).container.querySelector('svg')!
    expect(b.style.getPropertyValue('--viz-label-size')).not.toBe('18.8px')
    expect(b.style.getPropertyValue('--viz-label-size')).toMatch(/px$/)
  })
})

describe('ComparisonPanel', () => {
  it('fixed scale, accessible svg, 11px labels', () => {
    const { container } = render(panel('four'))
    const svg = container.querySelector('svg.viz-comparison-svg')!
    expect(svg.getAttribute('role')).toBe('img')
    const desc = container.querySelector(`#${svg.getAttribute('aria-describedby')}`)!
    expect(desc.textContent).toContain('4 rushers, 7 in coverage')
    expect(svg.getAttribute('viewBox')).toBe('0 0 400 230')
    expect((svg as SVGElement).style.getPropertyValue('--viz-label-size')).toBe('14.1px')
    expect(panelLabelSize(400)).toBe(14.1)
    expect(Math.abs(renderedPx(14.1, 400, 312) - 11)).toBeLessThan(0.05)
    expect(css).toMatch(/\.viz-comparison-svg\s*\{[^}]*width:\s*312px;[^}]*max-width:\s*100%/)
  })

  it('marker radius leaves a gap of at least 1.5x the diameter between neighbours', () => {
    expect(PANEL_MARKER_R).toBe(5)
    expect(25 - 2 * PANEL_MARKER_R).toBeGreaterThanOrEqual(1.5 * 2 * PANEL_MARKER_R)
    const { container } = render(panel('four'))
    const circles = Array.from(container.querySelectorAll('svg.viz-comparison-svg circle.viz-marker-circle'))
    expect(circles.length).toBe(11)
    for (const c of circles) expect(c.getAttribute('r')).toBe(String(PANEL_MARKER_R))
  })

  it('geometry is independent of metrics', () => {
    const { container, rerender } = render(panel('four', { metrics: <p>one</p> }))
    const a = container.querySelector('svg')!.outerHTML
    rerender(panel('four', { metrics: <div><p>two</p><p>three</p></div> }))
    expect(container.querySelector('svg')!.outerHTML).toBe(a)
  })

  it('extra rusher annotation and ring only on five_plus', () => {
    const five = render(panel('five_plus')).container
    expect(five.querySelector('.viz-annotation')?.textContent).toBe('Extra rusher')
    expect(five.querySelector('.viz-ring.viz-dashed')).not.toBeNull()
    cleanup()
    const four = render(panel('four')).container
    expect(four.querySelector('.viz-annotation')).toBeNull()
    expect(four.querySelector('.viz-ring')).toBeNull()
  })

  it('badge, alignment label and caption', () => {
    const { container, getByText } = render(
      panel('five_plus', { caption: 'Example of the 5+ rusher category, not a reconstruction of any play.' }),
    )
    expect(container.querySelector('.viz-badge')?.textContent).toBe('Illustrative')
    expect(container.querySelectorAll('.viz-badge')).toHaveLength(1)
    getByText('Illustrative alignment')
    getByText('Example of the 5+ rusher category, not a reconstruction of any play.')
  })

  it('layout container and css rules', () => {
    const { container } = render(<ComparisonLayout>{panel('four')}</ComparisonLayout>)
    expect(container.querySelector('.viz-comparison')).not.toBeNull()
    expect(css).toContain('@media (min-width: 696px)')
    expect(css).not.toContain('overflow-x')
  })

  it('legend lists all entries', () => {
    const { getByText } = render(panel('four'))
    for (const l of ['Offense', 'Defense', 'Rush', 'Extra rusher']) getByText(l)
  })
})
