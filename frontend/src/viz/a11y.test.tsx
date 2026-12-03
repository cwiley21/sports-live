import { describe, it, expect, afterEach } from 'vitest'
import { render, cleanup, fireEvent } from '@testing-library/react'
import type { ReactNode } from 'react'
import { FieldProjectionContext, FootballField } from './surfaces/FootballField'
import { createProjection } from './core/projection'
import { usePlotSelection, type PlotSelection } from './interaction/usePlotSelection'
import { ScatterPlot } from './plots/ScatterPlot'
import { ZoneFills, type ZoneCell } from './plots/ZonePlot'
import { HexUnderlay } from './plots/HexPlot'
import { DensityPlot } from './plots/DensityPlot'
import { LayerStack } from './primitives/LayerStack'
import { Marker } from './primitives/Marker'
import type { HexBin } from './plots/hexbin'

afterEach(cleanup)

const proj = createProjection({ bounds: { xmin: -30, xmax: 30, ymin: -10, ymax: 50 }, width: 600, height: 600 })

function Host({ children }: { children: (s: PlotSelection) => ReactNode }) {
  const s = usePlotSelection()
  return (
    <div data-testid="root" {...s.rootProps}>
      <svg>
        <FieldProjectionContext.Provider value={proj}>{children(s)}</FieldProjectionContext.Provider>
      </svg>
    </div>
  )
}

const pts = (n: number) => Array.from({ length: n }, (_, i) => ({ x: (i % 20) - 10, y: Math.floor(i / 20) * 2 }))
const cell = (id: string): ZoneCell => ({ id, d: 'M0 0L5 0L5 5Z', tone: 'above', opacity: 0.4 })
const bin = (i: number): HexBin => ({
  key: `b${i}`,
  q: i,
  r: 0,
  fga: 3,
  made: 1,
  fgPct: 1 / 3,
  center: { x: (i % 20) - 10, y: 5 + Math.floor(i / 20) * 3 },
})

describe('ScatterPlot selection', () => {
  it('marks are buttons with labels; Enter pins; Escape clears', () => {
    const { container, getByTestId } = render(
      <Host>{(s) => <ScatterPlot primary={pts(3)} secondary={[]} selection={s} labelOf={(k) => `Shot ${k}`} />}</Host>,
    )
    const circles = container.querySelectorAll('circle.viz-scatter-filled')
    expect(circles).toHaveLength(3)
    circles.forEach((c, i) => {
      expect(c.getAttribute('role')).toBe('button')
      expect(c.getAttribute('tabindex')).toBe('0')
      expect(c.getAttribute('aria-pressed')).toBe('false')
      expect(c.getAttribute('aria-label')).toBe(`Shot p${i}`)
    })
    fireEvent.keyDown(circles[0], { key: 'Enter' })
    expect(container.querySelectorAll('circle.viz-scatter-filled')[0].getAttribute('aria-pressed')).toBe('true')
    fireEvent.keyDown(getByTestId('root'), { key: 'Escape' })
    expect(container.querySelectorAll('circle.viz-scatter-filled')[0].getAttribute('aria-pressed')).toBe('false')
    fireEvent.click(container.querySelectorAll('circle.viz-scatter-filled')[1])
    expect(container.querySelectorAll('circle.viz-scatter-filled')[1].getAttribute('aria-pressed')).toBe('true')
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(container.querySelectorAll('circle.viz-scatter-filled')[1].getAttribute('aria-pressed')).toBe('false')
  })

  it('draws every hit circle before every visible mark and keys the hit circle (WR-03)', () => {
    const { container } = render(<Host>{(s) => <ScatterPlot primary={pts(3)} secondary={[]} selection={s} />}</Host>)
    const kids = Array.from(container.querySelectorAll('.viz-scatter > circle'))
    expect(kids.map((c) => c.getAttribute('class'))).toEqual([
      'viz-scatter-hit', 'viz-scatter-hit', 'viz-scatter-hit',
      'viz-scatter-filled', 'viz-scatter-filled', 'viz-scatter-filled',
    ])
    expect(kids.slice(0, 3).map((c) => c.getAttribute('data-mark-key'))).toEqual(['p0', 'p1', 'p2'])
    fireEvent.click(kids[1])
    expect(container.querySelectorAll('circle.viz-scatter-filled')[1].getAttribute('aria-pressed')).toBe('true')
  })

  it('dense boundary: 50 marks are tab stops, 51 are not', () => {
    const at50 = render(<Host>{(s) => <ScatterPlot primary={pts(50)} secondary={[]} selection={s} />}</Host>)
    expect(at50.container.querySelectorAll('circle.viz-scatter-filled[tabindex="0"]')).toHaveLength(50)
    cleanup()
    const at51 = render(<Host>{(s) => <ScatterPlot primary={pts(51)} secondary={[]} selection={s} />}</Host>)
    expect(at51.container.querySelectorAll('circle.viz-scatter-filled')).toHaveLength(51)
    expect(at51.container.querySelectorAll('[tabindex]')).toHaveLength(0)
    expect(at51.container.querySelectorAll('[role="button"]')).toHaveLength(0)
    expect(at51.container.querySelectorAll('.viz-scatter-hit')).toHaveLength(0)
  })

  it('names the group, describes it, and never makes crosses buttons', () => {
    const { container } = render(
      <Host>
        {(s) => (
          <ScatterPlot
            primary={pts(2)}
            secondary={pts(2)}
            selection={s}
            label="Shots, Test Player, 2025"
            describedBy="sum-1"
          />
        )}
      </Host>,
    )
    const g = container.querySelector('g.viz-scatter')!
    expect(g.getAttribute('role')).toBe('group')
    expect(g.getAttribute('aria-label')).toBe('Shots, Test Player, 2025')
    expect(g.getAttribute('aria-describedby')).toBe('sum-1')
    expect(container.querySelectorAll('.viz-scatter-cross [role="button"]')).toHaveLength(0)
  })

  it('without selection or label renders no roles', () => {
    const { container } = render(<Host>{() => <ScatterPlot primary={pts(2)} secondary={[]} />}</Host>)
    expect(container.querySelectorAll('[role],[tabindex]')).toHaveLength(0)
  })
})

describe('ZoneFills selection', () => {
  it('cells are named buttons; Enter pins; click toggles', () => {
    const cells = [cell('a'), cell('b'), cell('c'), cell('d')]
    const { container } = render(<Host>{(s) => <ZoneFills cells={cells} selection={s} labelOf={(k) => `Zone ${k}!`} />}</Host>)
    const paths = () => container.querySelectorAll('path.viz-zone')
    expect(paths()).toHaveLength(4)
    paths().forEach((p) => {
      expect(p.getAttribute('data-zone')).toBeTruthy()
      expect(p.getAttribute('role')).toBe('button')
      expect(p.getAttribute('tabindex')).toBe('0')
      expect(p.getAttribute('aria-label')).toMatch(/^Zone .!$/)
    })
    fireEvent.keyDown(paths()[0], { key: 'Enter' })
    expect(paths()[0].getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(paths()[0])
    expect(paths()[0].getAttribute('aria-pressed')).toBe('false')
    fireEvent.click(paths()[1])
    expect(paths()[1].getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(paths()[1])
    expect(paths()[1].getAttribute('aria-pressed')).toBe('false')
  })

  it('legacy path has no role or tabindex and onHighlight still fires', () => {
    const seen: (string | null)[] = []
    const { container } = render(
      <Host>{() => <ZoneFills cells={[cell('a')]} onHighlight={(id) => seen.push(id)} />}</Host>,
    )
    const p = container.querySelector('path.viz-zone')!
    expect(p.hasAttribute('role')).toBe(false)
    expect(p.hasAttribute('tabindex')).toBe(false)
    fireEvent.mouseEnter(p)
    expect(seen).toEqual(['a'])
  })
})

describe('HexUnderlay selection', () => {
  const many = Array.from({ length: 60 }, (_, i) => bin(i))
  it('dense bins are not tab stops but click still pins', () => {
    const { container } = render(<Host>{(s) => <HexUnderlay bins={many} nmax={3} minSample={2} selection={s} />}</Host>)
    const paths = () => container.querySelectorAll('path.viz-hex')
    expect(paths().length).toBeGreaterThan(50)
    expect(container.querySelectorAll('[tabindex]')).toHaveLength(0)
    expect(container.querySelectorAll('[role="button"]')).toHaveLength(0)
    fireEvent.click(paths()[0])
    expect(container.querySelectorAll('path.viz-hex')[0].getAttribute('data-mark-key')).toBe('b0')
  })

  it('sparse bins are focusable', () => {
    const few = many.slice(0, 10)
    const { container } = render(<Host>{(s) => <HexUnderlay bins={few} nmax={3} minSample={2} selection={s} />}</Host>)
    const paths = container.querySelectorAll('path.viz-hex')
    expect(paths).toHaveLength(10)
    paths.forEach((p) => expect(p.getAttribute('role')).toBe('button'))
    fireEvent.keyDown(paths[0], { key: ' ' })
    expect(container.querySelectorAll('path.viz-hex')[0].getAttribute('aria-pressed')).toBe('true')
  })

  it('still calls legacy onSelect', () => {
    const calls: (string | null)[] = []
    const { container } = render(
      <Host>{() => <HexUnderlay bins={many.slice(0, 3)} nmax={3} minSample={2} onSelect={(k) => calls.push(k)} />}</Host>,
    )
    fireEvent.click(container.querySelector('path.viz-hex')!)
    expect(calls).toEqual(['b0'])
  })
})

describe('markup in labels', () => {
  it('renders as attribute text, never as an element', () => {
    const evil = '<img src=x onerror=alert(1)>'
    const { container } = render(
      <Host>
        {(s) => (
          <>
            <ScatterPlot primary={pts(1)} secondary={[]} selection={s} labelOf={() => evil} />
            <ZoneFills cells={[cell('a')]} selection={s} labelOf={() => evil} />
          </>
        )}
      </Host>,
    )
    expect(container.querySelector('circle.viz-scatter-filled')!.getAttribute('aria-label')).toBe(evil)
    expect(container.querySelector('path.viz-zone')!.getAttribute('aria-label')).toBe(evil)
    expect(container.querySelector('img')).toBeNull()
  })
})

describe('LayerStack selection', () => {
  const field = (children: ReactNode) => (
    <FootballField title="Field" description="A field" interactive>
      {children}
    </FootballField>
  )
  const markers = (n: number) =>
    Array.from({ length: n }, (_, i) => (
      <Marker key={`m${i}`} x={10 + (i % 30)} y={20 + Math.floor(i / 30)} r={2} shape="circle" label={`Player ${i}`} />
    ))

  function Stack({ n, selection }: { n: number; selection: boolean }) {
    const s = usePlotSelection()
    return field(
      <LayerStack
        selection={selection ? s : undefined}
        keyOf={(_c, i) => `k${i}`}
        onSelect={selection ? undefined : () => {}}
      >
        {markers(n)}
      </LayerStack>,
    )
  }

  it('keeps legacy onSelect behaviour', () => {
    let hits = 0
    const { container } = render(
      field(
        <LayerStack onSelect={() => hits++}>{markers(2)}</LayerStack>,
      ),
    )
    const btn = container.querySelector('g.viz-selectable')!
    expect(btn.getAttribute('role')).toBe('button')
    expect(btn.getAttribute('tabindex')).toBe('0')
    fireEvent.keyDown(btn, { key: 'Enter' })
    fireEvent.keyDown(btn, { key: ' ' })
    expect(hits).toBe(2)
  })

  it('with a selection: aria-pressed, labels, Enter then Space toggles', () => {
    const { container } = render(<Stack n={3} selection />)
    const btns = () => container.querySelectorAll('g.viz-selectable')
    expect(btns()).toHaveLength(3)
    expect(btns()[0].getAttribute('aria-label')).toBe('Player 0')
    expect(btns()[0].getAttribute('aria-pressed')).toBe('false')
    fireEvent.keyDown(btns()[0], { key: 'Enter' })
    expect(btns()[0].getAttribute('aria-pressed')).toBe('true')
    fireEvent.keyDown(btns()[0], { key: ' ' })
    expect(btns()[0].getAttribute('aria-pressed')).toBe('false')
  })

  it('dense stacks drop roles and tab stops', () => {
    const { container } = render(<Stack n={51} selection />)
    expect(container.querySelectorAll('g.viz-selectable')).toHaveLength(51)
    expect(container.querySelectorAll('[role="button"]')).toHaveLength(0)
    expect(container.querySelectorAll('[tabindex]')).toHaveLength(0)
  })
})

describe('Marker description', () => {
  it('renders a title child only when described', () => {
    const { container } = render(
      <FootballField title="Field" description="A field">
        <Marker x={10} y={20} r={2} shape="circle" description="Left tackle, illustrative" />
        <Marker x={20} y={20} r={2} shape="circle" />
      </FootballField>,
    )
    const markers = container.querySelectorAll('g.viz-marker')
    expect(markers[0].querySelector('title')?.textContent).toBe('Left tackle, illustrative')
    expect(markers[1].querySelector('title')).toBeNull()
  })
})

describe('DensityPlot accessible name', () => {
  const dpts = Array.from({ length: 40 }, (_, i) => ({ x: (i % 8) - 4, y: 5 + Math.floor(i / 8) }))
  it('is a named group with no marks', () => {
    const { container } = render(
      <Host>{() => <DensityPlot points={dpts} label="Shot density" describedBy="dens-sum" />}</Host>,
    )
    const g = container.querySelector('g[role="group"]')!
    expect(g.getAttribute('aria-label')).toBe('Shot density')
    expect(g.getAttribute('aria-describedby')).toBe('dens-sum')
    expect(container.querySelectorAll('[role="button"],[tabindex]')).toHaveLength(0)
  })

  it('keeps the empty state', () => {
    const { container } = render(<Host>{() => <DensityPlot points={[]} label="Shot density" />}</Host>)
    expect(container.textContent).toContain('No shots to plot.')
  })
})
