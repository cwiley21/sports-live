import { describe, it, expect, afterEach, vi } from 'vitest'
import { render, cleanup, fireEvent } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { FootballField } from '../surfaces/FootballField'
import { Marker } from './Marker'
import { Arrow } from './Arrow'
import { Path } from './Path'
import { Polygon } from './Polygon'
import { LayerStack } from './LayerStack'
import { Annotation } from './Annotation'
import { Legend } from './Legend'

// Resolved from this module, not the process cwd. A string path is used because
// the jsdom environment replaces the global URL class, which node:fs rejects.
const css: string = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../viz.css'), 'utf8')

afterEach(cleanup)

const base = { title: 'Field', description: 'A football field' }
const sq = [{ x: 10, y: 40 }, { x: 20, y: 40 }, { x: 20, y: 50 }, { x: 10, y: 50 }]

describe('primitives', () => {
  it('marker with null x renders nothing', () => {
    const { container } = render(
      <FootballField {...base}>
        <Marker x={null} y={50} r={5} shape="circle" />
        <Marker x={20} y={null} r={5} shape="cross" />
      </FootballField>,
    )
    expect(container.querySelector('.viz-marker')).toBeNull()
  })

  it('marker shapes are circle, cross or dot', () => {
    const { container } = render(
      <FootballField {...base}>
        <Marker x={10} y={50} r={5} shape="circle" />
        <Marker x={20} y={50} r={5} shape="cross" />
        <Marker x={30} y={50} r={5} shape="dot" />
      </FootballField>,
    )
    const shapes = Array.from(container.querySelectorAll('[data-shape]')).map((e) => e.getAttribute('data-shape'))
    expect(shapes).toEqual(['circle', 'cross', 'dot'])
  })

  it('two Arrow ids differ', () => {
    const { container } = render(
      <FootballField {...base}>
        <Arrow from={{ x: 5, y: 30 }} to={{ x: 25, y: 60 }} trimStart={2} trimEnd={4} />
        <Arrow from={{ x: 5, y: 35 }} to={{ x: 25, y: 65 }} trimStart={2} trimEnd={4} />
      </FootballField>,
    )
    const heads = Array.from(container.querySelectorAll('marker')).map((m) => m.id)
    expect(heads).toHaveLength(2)
    expect(heads[0]).not.toBe(heads[1])
    const paths = Array.from(container.querySelectorAll('path.viz-arrow-line'))
    expect(paths).toHaveLength(2)
    paths.forEach((p, i) => expect(p.getAttribute('marker-end')).toBe(`url(#${heads[i]})`))
  })

  it('arrowhead marker is sized in user space, independent of stroke width', () => {
    const { container } = render(
      <FootballField {...base}>
        <Arrow from={{ x: 5, y: 30 }} to={{ x: 25, y: 60 }} />
      </FootballField>,
    )
    expect(container.querySelector('marker')!.getAttribute('markerUnits')).toBe('userSpaceOnUse')
  })

  it('arrow shorter than its trims renders nothing', () => {
    const { container } = render(
      <FootballField {...base}>
        <Arrow from={{ x: 5, y: 30 }} to={{ x: 5.1, y: 30 }} trimStart={5} trimEnd={5} />
      </FootballField>,
    )
    expect(container.querySelector('.viz-arrow')).toBeNull()
  })

  it('arrow with null or non-finite endpoints renders nothing and does not throw', () => {
    const { container } = render(
      <FootballField {...base}>
        <Arrow from={null} to={{ x: 5, y: 30 }} />
        <Arrow from={{ x: 5, y: 30 }} to={null} />
        <Arrow from={{ x: Infinity, y: 30 }} to={{ x: 5, y: 30 }} />
        <Arrow from={{ x: 5, y: 30 }} to={{ x: 5, y: NaN }} />
      </FootballField>,
    )
    expect(container.querySelector('.viz-arrow')).toBeNull()
    expect(container.innerHTML).not.toContain('NaN')
  })

  it('path breaks at null points', () => {
    const { container } = render(
      <FootballField {...base}>
        <Path points={[{ x: 5, y: 30 }, { x: 6, y: 35 }, null, { x: 8, y: 40 }, { x: 9, y: 45 }]} />
      </FootballField>,
    )
    expect(container.querySelectorAll('path.viz-path-line')).toHaveLength(2)
  })

  it('LayerStack order', () => {
    const { container } = render(
      <FootballField {...base}>
        <LayerStack>
          <Marker x={10} y={50} r={5} shape="dot" />
          <Arrow from={{ x: 5, y: 30 }} to={{ x: 25, y: 60 }} />
          <Polygon points={sq} />
          <Path points={[{ x: 5, y: 30 }, { x: 6, y: 35 }]} />
        </LayerStack>
      </FootballField>,
    )
    const order = Array.from(container.querySelectorAll('[data-layer]'))
      .map((g) => g.getAttribute('data-layer'))
      .filter((l) => l !== 'content')
    expect(order).toEqual(['surface', 'zone', 'path', 'vector', 'marker'])
  })

  it('unknown layers are warned about and still rendered (never dropped)', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const { container } = render(
      <FootballField {...base}>
        <LayerStack>
          {/* @ts-expect-error 'foo' is not a RenderLayer; simulating an untyped caller */}
          <Marker x={10} y={50} r={5} shape="dot" layer="foo" />
          {/* @ts-expect-error 'surface' is drawn by the field, not a child layer */}
          <Marker x={20} y={50} r={5} shape="dot" layer="surface" />
        </LayerStack>
      </FootballField>,
    )
    expect(container.querySelectorAll('[data-layer="marker"] .viz-marker')).toHaveLength(2)
    expect(warn).toHaveBeenCalledTimes(2)
    expect(warn.mock.calls[0][0]).toContain('foo')
    warn.mockRestore()
  })

  it('decorative layers have pointer-events none', () => {
    expect(css).toMatch(/\.viz-decorative\s*\{[^}]*pointer-events:\s*none/)
    const { container } = render(
      <FootballField {...base}>
        <LayerStack>
          <Marker x={10} y={50} r={5} shape="dot" />
          <Arrow from={{ x: 5, y: 30 }} to={{ x: 25, y: 60 }} />
          <Polygon points={sq} />
          <Path points={[{ x: 5, y: 30 }, { x: 6, y: 35 }]} />
        </LayerStack>
      </FootballField>,
    )
    for (const l of ['zone', 'path', 'vector']) {
      expect(container.querySelector(`[data-layer="${l}"]`)!.getAttribute('class')).toContain('viz-decorative')
    }
    // markers are not interactive without onSelect
    expect(container.querySelector('[data-layer="marker"]')!.getAttribute('class')).toContain('viz-decorative')
  })

  it('marker group is interactive only with onSelect', () => {
    const { container } = render(
      <FootballField {...base}>
        <LayerStack onSelect={() => {}}>
          <Marker x={10} y={50} r={5} shape="dot" />
        </LayerStack>
      </FootballField>,
    )
    expect(container.querySelector('[data-layer="marker"]')!.getAttribute('class')).toContain('viz-interactive')
  })

  it('interactive markers are focusable buttons with accessible names and keyboard support', () => {
    const onSelect = vi.fn()
    const { container } = render(
      <FootballField {...base} interactive>
        <LayerStack onSelect={onSelect}>
          <Marker x={10} y={50} r={5} shape="dot" label="QB" />
          <Marker x={20} y={50} r={5} shape="cross" />
        </LayerStack>
      </FootballField>,
    )
    const svg = container.querySelector('svg')!
    expect(svg.getAttribute('role')).toBe('group')
    expect(container.querySelector(`#${svg.getAttribute('aria-labelledby')}`)?.textContent).toBe('Field')
    const buttons = Array.from(container.querySelectorAll('[role="button"]'))
    expect(buttons).toHaveLength(2)
    expect(buttons.map((b) => b.getAttribute('aria-label'))).toEqual(['QB', 'Marker'])
    buttons.forEach((b) => expect(b.getAttribute('tabindex')).toBe('0'))
    fireEvent.click(buttons[0])
    fireEvent.keyDown(buttons[0], { key: 'Enter' })
    fireEvent.keyDown(buttons[1], { key: ' ' })
    fireEvent.keyDown(buttons[1], { key: 'a' })
    expect(onSelect).toHaveBeenCalledTimes(3)
  })

  it('non-interactive field keeps role="img" and has no buttons', () => {
    const { container } = render(
      <FootballField {...base}>
        <LayerStack>
          <Marker x={10} y={50} r={5} shape="dot" label="QB" />
        </LayerStack>
      </FootballField>,
    )
    expect(container.querySelector('svg')!.getAttribute('role')).toBe('img')
    expect(container.querySelector('[role="button"]')).toBeNull()
  })

  it('stroke styling is non-scaling and hex-free', () => {
    expect(css).toContain('non-scaling-stroke')
    const start = css.indexOf('/* Primitives')
    expect(start).toBeGreaterThanOrEqual(0)
    const primitivesCss = css.slice(start)
    expect(primitivesCss.length).toBeGreaterThan(100)
    expect(primitivesCss).not.toMatch(/#[0-9a-fA-F]{3,8}\b/)
  })
})

describe('Arrow width/fill and Polygon fill/solid/dashed', () => {
  it('Arrow width sets stroke-width; absent leaves the attribute off', () => {
    const { container } = render(
      <FootballField {...base}>
        <Arrow from={{ x: 5, y: 30 }} to={{ x: 25, y: 60 }} width={7} />
        <Arrow from={{ x: 5, y: 35 }} to={{ x: 25, y: 65 }} />
        <Arrow from={{ x: 5, y: 35 }} to={{ x: 25, y: 65 }} width={NaN} />
      </FootballField>,
    )
    const paths = container.querySelectorAll('path.viz-arrow-line')
    expect(paths[0].getAttribute('stroke-width')).toBe('7')
    expect(paths[1].hasAttribute('stroke-width')).toBe(false)
    expect(paths[2].hasAttribute('stroke-width')).toBe(false)
  })
  it('Arrow fill sets --viz-tone on the group so line and head follow it', () => {
    const { container } = render(
      <FootballField {...base}>
        <Arrow from={{ x: 5, y: 30 }} to={{ x: 25, y: 60 }} fill="#4fc3f7" />
        <Arrow from={{ x: 5, y: 35 }} to={{ x: 25, y: 65 }} tone="alert" />
      </FootballField>,
    )
    const gs = container.querySelectorAll('g.viz-arrow')
    expect((gs[0] as SVGElement).style.getPropertyValue('--viz-tone')).toBe('#4fc3f7')
    expect(gs[1].getAttribute('class')).toContain('viz-tone-alert')
    expect((gs[1] as SVGElement).style.getPropertyValue('--viz-tone')).toBe('')
  })
  it('Polygon solid, dashed, fill and edge', () => {
    const { container } = render(
      <FootballField {...base}>
        <Polygon points={sq} solid dashed fill="#f5f5f0" edge="#ffffff" />
        <Polygon points={sq} />
      </FootballField>,
    )
    const [a, b] = Array.from(container.querySelectorAll('polygon')) as SVGElement[]
    expect(a.style.fillOpacity).toBe('1')
    expect(a.getAttribute('class')).toContain('viz-dashed')
    expect(a.style.getPropertyValue('--viz-tone')).toBe('#f5f5f0')
    expect(a.style.stroke).toBe('rgb(255, 255, 255)')
    expect(b.getAttribute('style')).toBeNull()
    expect(b.getAttribute('class')).not.toContain('viz-dashed')
  })
})

describe('integrated field', () => {
  const scene = (
    <LayerStack>
      <Polygon points={sq} layer="highlight" />
      <Annotation x={15} y={45} text="<b>note</b>" />
      <Marker x={10} y={50} r={5} shape="dot" />
      <Path points={[{ x: 5, y: 30 }, { x: 6, y: 35 }]} />
      <Polygon points={sq} />
    </LayerStack>
  )

  it('layer order in field', () => {
    const { container } = render(<FootballField {...base}>{scene}</FootballField>)
    const order = Array.from(container.querySelectorAll('[data-layer]'))
      .map((g) => g.getAttribute('data-layer'))
      .filter((l) => l !== 'content')
    expect(order).toEqual(['surface', 'zone', 'path', 'marker', 'annotation', 'highlight'])
  })

  it('svg has no fixed width or height', () => {
    const results = [360, 1024].map((w) => {
      const { container, unmount } = render(
        <div style={{ width: `${w}px` }}>
          <FootballField {...base}>{scene}</FootballField>
        </div>,
      )
      const svg = container.querySelector('svg')!
      const r = {
        width: svg.getAttribute('width'),
        height: svg.getAttribute('height'),
        cls: svg.getAttribute('class'),
        viewBox: svg.getAttribute('viewBox'),
        order: Array.from(container.querySelectorAll('[data-layer]')).map((g) => g.getAttribute('data-layer')),
      }
      unmount()
      return r
    })
    for (const r of results) {
      expect(r.width).toBeNull()
      expect(r.height).toBeNull()
      expect(r.cls).toContain('viz-svg')
    }
    expect(results[0].viewBox).toBe(results[1].viewBox)
    expect(results[0].order).toEqual(results[1].order)
  })

  it('annotation pointer-events none', () => {
    expect(css).toMatch(/\.viz-annotation\s*\{[^}]*pointer-events:\s*none/)
    const { container } = render(<FootballField {...base}>{scene}</FootballField>)
    const text = container.querySelector('text.viz-annotation')!
    // rendered as text, never parsed as markup
    expect(text.textContent).toBe('<b>note</b>')
    expect(text.querySelector('b')).toBeNull()
    expect(container.querySelector('[data-layer="annotation"]')!.getAttribute('class')).toContain('viz-decorative')
  })

  it('legend swatch and text', () => {
    const { container } = render(
      <Legend
        provenance="illustrative"
        entries={[
          { label: 'Pass', shape: 'circle' },
          { label: 'Run', shape: 'cross', tone: 'secondary' },
          { label: 'Sack', shape: 'dot', tone: 'alert' },
        ]}
      />,
    )
    const items = container.querySelectorAll('li.viz-legend-item')
    expect(items).toHaveLength(4)
    const entryItems = Array.from(items).slice(0, 3)
    for (const li of entryItems) {
      expect(li.querySelector('[data-shape]')).not.toBeNull()
      expect((li.querySelector('.viz-legend-label')!.textContent ?? '').length).toBeGreaterThan(0)
    }
    expect(container.textContent).toContain('Illustrative')
    const { container: c2 } = render(<Legend entries={[{ label: 'A', shape: 'dot' }]} provenance="observed" />)
    expect(c2.textContent).not.toContain('Illustrative')
  })

  it('legend renders chip, band, size-key, missing and dashed swatches with visible text', () => {
    const { container } = render(
      <Legend
        surface="basketball"
        entries={[
          { kind: 'chip', label: 'Wood', cssVar: '--viz-wood' },
          { kind: 'band', label: 'Most shots', step: 5 },
          { kind: 'size-key', label: '40 shots', radiusFt: 1.9 },
          { kind: 'missing', label: 'No value' },
          { kind: 'dashed', label: 'Few shots' },
          { label: 'Make', shape: 'dot' },
        ]}
      />,
    )
    const items = container.querySelectorAll('li.viz-legend-item')
    expect(items).toHaveLength(6)
    expect(Array.from(items).map((li) => li.querySelector('.viz-legend-label')!.textContent)).toEqual([
      'Wood', 'Most shots', '40 shots', 'No value', 'Few shots', 'Make',
    ])
    expect(container.querySelector('.viz-legend-chip')!.getAttribute('style')).toContain('var(--viz-wood)')
    expect(container.querySelector('.viz-density-swatch--5')).not.toBeNull()
    const hex = container.querySelector('svg.viz-legend-swatch--size path.viz-hex')!
    expect(hex.getAttribute('d')).not.toMatch(/NaN/)
    expect(container.querySelector('.viz-legend-dashed')).not.toBeNull()
    expect(container.querySelector('ul')!.getAttribute('aria-label')).toBe('Legend')
  })

  it('legend missing entry shows the dash glyph, the label and no band fill', () => {
    const { container } = render(<Legend entries={[{ kind: 'missing', label: 'No value' }]} />)
    const li = container.querySelector('li.viz-legend-item')!
    const sw = li.querySelector('.viz-legend-missing')!
    expect(sw.textContent).toBe('—')
    expect(li.querySelector('.viz-legend-label')!.textContent).toBe('No value')
    expect(sw.className).not.toMatch(/viz-density-swatch/)
    expect(li.querySelector('[class*="viz-density-swatch"]')).toBeNull()
  })

  it('legend ignores an unsafe cssVar for a chip', () => {
    const { container } = render(<Legend entries={[{ kind: 'chip', label: 'X', cssVar: 'red; x: y' }]} />)
    expect(container.querySelector('.viz-legend-chip')!.getAttribute('style') ?? '').not.toContain('red')
  })

  it('legend swatch class follows the surface prop', () => {
    const cases: [Parameters<typeof Legend>[0]['surface'], string[], string[]][] = [
      [undefined, ['viz-field', 'viz-legend-swatch', 'viz-chip-football'], []],
      ['basketball', ['viz-legend-swatch', 'viz-chip-basketball'], ['viz-court', 'viz-field']],
      ['baseball', ['viz-legend-swatch', 'viz-chip-baseball'], ['viz-diamond', 'viz-field']],
      ['strike-zone', ['viz-legend-swatch', 'viz-chip-strike-zone'], ['viz-strikezone', 'viz-field']],
    ]
    for (const [surface, has, hasNot] of cases) {
      const { container } = render(<Legend surface={surface} entries={[{ label: 'A', shape: 'dot' }]} />)
      const cls = container.querySelector('svg')!.classList
      for (const c of has) expect(cls.contains(c)).toBe(true)
      for (const c of hasNot) expect(cls.contains(c)).toBe(false)
    }
  })

  it('legend tolerates duplicate labels without duplicate-key warnings', () => {
    const err = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { container } = render(<Legend entries={[{ label: 'Pass', shape: 'circle' }, { label: 'Pass', shape: 'cross' }]} />)
    expect(container.querySelectorAll('li.viz-legend-item')).toHaveLength(2)
    expect(err).not.toHaveBeenCalled()
    err.mockRestore()
  })

  it('two instances no duplicate ids', () => {
    const { container } = render(
      <div>
        <FootballField {...base}>
          <Arrow from={{ x: 5, y: 30 }} to={{ x: 25, y: 60 }} />
          {scene}
        </FootballField>
        <FootballField {...base}>
          <Arrow from={{ x: 5, y: 30 }} to={{ x: 25, y: 60 }} />
          {scene}
        </FootballField>
      </div>,
    )
    const ids = Array.from(container.querySelectorAll('[id]')).map((e) => e.id)
    expect(ids.length).toBeGreaterThanOrEqual(6)
    expect(new Set(ids).size).toBe(ids.length)
  })
})

describe('Polygon edgeWidth and Path width (phase 25.1)', () => {
  const wrap = (n: React.ReactNode) => render(<FootballField {...base}>{n}</FootballField>).container
  it('Polygon edgeWidth sets strokeWidth only when given', () => {
    expect(wrap(<Polygon points={sq} edgeWidth={1.5} />).querySelector('polygon')!.style.strokeWidth).toBe('1.5')
    cleanup()
    expect(wrap(<Polygon points={sq} />).querySelector('polygon')!.style.strokeWidth).toBe('')
  })
  it('Path width sets strokeWidth only when given and keeps dashed', () => {
    const pts = [{ x: 5, y: 30 }, { x: 6, y: 35 }]
    const a = wrap(<Path points={pts} width={1} dashed />).querySelector('path.viz-path-line') as SVGPathElement
    expect(a.style.strokeWidth).toBe('1')
    expect(a.classList.contains('viz-dashed')).toBe(true)
    cleanup()
    const b = wrap(<Path points={pts} />).querySelector('path.viz-path-line') as SVGPathElement
    expect(b.style.strokeWidth).toBe('')
  })
})
