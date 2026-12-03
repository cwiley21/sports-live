import { describe, it, expect, afterEach, vi } from 'vitest'
import { render, cleanup, fireEvent } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { ReactNode } from 'react'
import { FieldProjectionContext } from '../surfaces/FootballField'
import { createProjection } from '../core/projection'
import { ZoneFills, ZoneLabels, type ZoneCell } from './ZonePlot'
import { ScatterPlot } from './ScatterPlot'

afterEach(cleanup)

const dir = dirname(fileURLToPath(import.meta.url))

const proj = createProjection({ bounds: { xmin: 0, xmax: 50, ymin: 0, ymax: 50 }, width: 500, height: 500 })
const wrap = (children: ReactNode) => (
  <svg>
    <FieldProjectionContext.Provider value={proj}>{children}</FieldProjectionContext.Provider>
  </svg>
)
const units = { name: 11, value: 13, halo: 3 }
const cell = (id: string, extra: Partial<ZoneCell> = {}): ZoneCell => ({
  id, d: 'M0 0L5 0L5 5Z', tone: 'above', opacity: 0.4, ...extra,
})

describe('ZoneFills', () => {
  it('transforms with the world matrix and applies tone and opacity', () => {
    const { container } = render(wrap(<ZoneFills cells={[cell('a'), cell('b', { tone: 'below', opacity: 0.2 })]} />))
    expect(container.querySelector('g.viz-zone-fills')?.getAttribute('transform')).toMatch(/^matrix\(/)
    const paths = container.querySelectorAll('path.viz-zone')
    expect(paths[0].classList.contains('viz-zone--above')).toBe(true)
    expect(paths[1].classList.contains('viz-zone--below')).toBe(true)
    expect((paths[1] as SVGPathElement).style.fillOpacity).toBe('0.2')
  })

  it('highlighted cell is drawn last regardless of input order', () => {
    const { container } = render(wrap(<ZoneFills cells={[cell('a', { highlighted: true }), cell('b'), cell('c')]} />))
    const ids = Array.from(container.querySelectorAll('path')).map((p) => p.getAttribute('data-zone'))
    expect(ids).toEqual(['b', 'c', 'a'])
    expect(container.querySelector('path:last-child')?.classList.contains('is-highlighted')).toBe(true)
  })

  it('uses the evenodd fill rule when requested', () => {
    const { container } = render(wrap(<ZoneFills cells={[cell('a', { evenOdd: true }), cell('b')]} />))
    const paths = container.querySelectorAll('path')
    expect(paths[0].getAttribute('fill-rule')).toBe('evenodd')
    expect(paths[1].getAttribute('fill-rule')).toBeNull()
  })

  it('hover callbacks fire and paths are not focusable', () => {
    const onHighlight = vi.fn()
    const { container } = render(wrap(<ZoneFills cells={[cell('a')]} onHighlight={onHighlight} />))
    const path = container.querySelector('path') as SVGPathElement
    fireEvent.mouseEnter(path)
    expect(onHighlight).toHaveBeenLastCalledWith('a')
    fireEvent.mouseLeave(path)
    expect(onHighlight).toHaveBeenLastCalledWith(null)
    expect(path.hasAttribute('tabindex')).toBe(false)
  })
})

describe('ZoneLabels', () => {
  const labelled = cell('a', {
    label: {
      x: 10, y: 10, anchor: 'middle',
      lines: [
        { kind: 'name', text: 'Paint' },
        { kind: 'value', text: '52%' },
        { kind: 'delta', text: '+3' },
        { kind: 'sample', text: 'n=12', italic: true },
      ],
    },
  })

  it('label line order is name, value, delta, sample, stacked top to bottom', () => {
    const { container } = render(wrap(<ZoneLabels cells={[labelled]} labelUnits={units} />))
    const texts = Array.from(container.querySelectorAll('text'))
    const kinds = texts.map((t) => Array.from(t.classList).find((c) => c.startsWith('viz-zone-text--')))
    expect(kinds).toEqual(['viz-zone-text--name', 'viz-zone-text--value', 'viz-zone-text--delta', 'viz-zone-text--sample'])
    const ys = texts.map((t) => Number(t.getAttribute('y')))
    expect([...ys].sort((x, y) => x - y)).toEqual(ys)
    expect(texts[1].getAttribute('font-size')).toBe('13')
    expect(texts[0].getAttribute('font-size')).toBe('11')
    expect(texts[0].getAttribute('stroke-width')).toBe('3')
    const center = proj.project(10, 10).py
    expect((ys[0] + ys[3]) / 2).toBeLessThan(center + 8)
  })

  it('italic line carries is-italic', () => {
    const { container } = render(wrap(<ZoneLabels cells={[labelled]} labelUnits={units} />))
    const texts = container.querySelectorAll('text')
    expect(texts[3].classList.contains('is-italic')).toBe(true)
    expect(texts[0].classList.contains('is-italic')).toBe(false)
  })

  it('leader line and dot render when a leader is given', () => {
    const withLeader = cell('b', {
      label: { x: 10, y: 10, anchor: 'start', lines: [{ kind: 'name', text: 'X' }], leader: { x1: 10, y1: 10, x2: 20, y2: 20 } },
    })
    const { container } = render(wrap(<ZoneLabels cells={[withLeader, labelled]} labelUnits={units} />))
    expect(container.querySelectorAll('.viz-zone-leader')).toHaveLength(1)
    const dot = container.querySelector('.viz-zone-leader-dot') as SVGCircleElement
    expect(Number(dot.getAttribute('r'))).toBeCloseTo(0.3 * proj.scale)
    expect(container.querySelector('text')?.getAttribute('text-anchor')).toBe('start')
  })

  it('renders label text as text nodes, not markup', () => {
    const evil = cell('e', { label: { x: 1, y: 1, anchor: 'middle', lines: [{ kind: 'name', text: '<b>x</b>' }] } })
    const { container } = render(wrap(<ZoneLabels cells={[evil]} labelUnits={units} />))
    expect(container.querySelector('b')).toBeNull()
    expect(container.querySelector('text')?.textContent).toBe('<b>x</b>')
  })
})

describe('ScatterPlot', () => {
  it('misses are drawn before makes (crosses precede circles in DOM order)', () => {
    const { container } = render(wrap(<ScatterPlot primary={[{ x: 5, y: 5 }]} secondary={[{ x: 8, y: 8 }, { x: 9, y: 9 }]} />))
    const all = Array.from(container.querySelectorAll('.viz-scatter-cross, .viz-scatter-filled'))
    expect(all.map((e) => e.classList.contains('viz-scatter-cross'))).toEqual([true, true, false])
  })

  it('each cross has a halo pair under the colored pair, sized by scale', () => {
    const { container } = render(wrap(<ScatterPlot primary={[]} secondary={[{ x: 8, y: 8 }]} crossSize={2} />))
    const lines = container.querySelectorAll('.viz-scatter-cross line')
    expect(lines).toHaveLength(4)
    expect(lines[0].classList.contains('viz-scatter-cross-halo')).toBe(true)
    expect(lines[2].classList.contains('viz-scatter-cross-halo')).toBe(false)
    const l = lines[0]
    expect(Math.abs(Number(l.getAttribute('x2')) - Number(l.getAttribute('x1')))).toBeCloseTo(2 * proj.scale)
  })

  it('renders exactly what it is given', () => {
    const pts = Array.from({ length: 30 }, (_, i) => ({ x: i, y: i }))
    const { container } = render(wrap(<ScatterPlot primary={pts} secondary={[]} />))
    expect(container.querySelectorAll('.viz-scatter-filled')).toHaveLength(30)
  })
})

describe('plot CSS', () => {
  it('plot renderers are sport-neutral', () => {
    for (const f of ['ZonePlot.tsx', 'ScatterPlot.tsx']) {
      expect(readFileSync(resolve(dir, f), 'utf8')).not.toMatch(/nba|nfl|court\b/i)
    }
  })
})
