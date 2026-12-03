import { describe, it, expect, afterEach, vi } from 'vitest'
import { render, cleanup, act } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { useRef } from 'react'
import { BasketballCourt } from './BasketballCourt'
import { COURT_LINES } from './courtGeometry'
import { useFieldProjection } from '../primitives/useFieldProjection'
import { useMeasuredWidth } from '../core/useMeasuredWidth'
import { unitsForPx } from '../core/text'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const base = { title: 'Court', description: 'A half court' }

function Probe() {
  const { project } = useFieldProjection()
  const p = project(0, 5.25)
  return <text data-testid="probe">{`${p.px},${p.py}`}</text>
}

describe('BasketballCourt', () => {
  it('renders a labelled svg with viewBox 0 0 52 49', () => {
    const { container } = render(<BasketballCourt {...base} />)
    const svg = container.querySelector('svg')!
    expect(svg.getAttribute('class')).toContain('viz-svg viz-court')
    expect(svg.getAttribute('viewBox')).toBe('0 0 52 49')
    expect(svg.getAttribute('role')).toBe('img')
    expect(container.querySelector(`#${svg.getAttribute('aria-labelledby')}`)?.textContent).toBe('Court')
    expect(container.querySelector(`#${svg.getAttribute('aria-describedby')}`)?.textContent).toBe('A half court')
  })

  it('two instances share no duplicate ids', () => {
    render(<div><BasketballCourt {...base} /><BasketballCourt {...base} /></div>)
    const ids = Array.from(document.querySelectorAll('[id]')).map((e) => e.id)
    expect(ids.length).toBe(4)
    expect(new Set(ids).size).toBe(4)
  })

  it('decorative mode hides the svg from assistive technology', () => {
    const { container } = render(<BasketballCourt {...base} decorative />)
    const svg = container.querySelector('svg')!
    expect(svg.getAttribute('aria-hidden')).toBe('true')
    expect(svg.getAttribute('focusable')).toBe('false')
    expect(svg.hasAttribute('role')).toBe(false)
  })

  it('draws wood, paint, underlay, lines, content in DOM order', () => {
    const { container } = render(
      <BasketballCourt {...base} underlay={<g data-testid="under" />}><g data-testid="over" /></BasketballCourt>,
    )
    const svg = container.querySelector('svg')!
    const idx = (sel: string) => Array.from(svg.querySelectorAll('*')).indexOf(svg.querySelector(sel)!)
    expect(idx('.viz-court-wood')).toBeLessThan(idx('.viz-court-paint'))
    expect(idx('.viz-court-paint')).toBeLessThan(idx('[data-layer="underlay"]'))
    expect(idx('[data-layer="underlay"]')).toBeLessThan(idx('[data-layer="lines"]'))
    expect(idx('[data-layer="lines"]')).toBeLessThan(idx('[data-layer="content"]'))
    expect(svg.querySelector('[data-layer="underlay"] [data-testid="under"]')).not.toBeNull()
    expect(svg.querySelector('[data-layer="content"] [data-testid="over"]')).not.toBeNull()
  })

  it('draws one path per court line with dashed variant', () => {
    const { container } = render(<BasketballCourt {...base} />)
    const paths = Array.from(container.querySelectorAll('[data-layer="lines"] path'))
    expect(paths.map((p) => p.getAttribute('data-line'))).toEqual(COURT_LINES.map((l) => l.id))
    expect(paths.every((p) => p.classList.contains('viz-court-line'))).toBe(true)
    expect(container.querySelectorAll('.viz-court-line--dash').length).toBe(1)
    expect(container.querySelector('[data-layer="lines"]')!.getAttribute('transform')).toBe('matrix(1 0 0 1 26 1)')
  })

  it('hoop projects to (26, 6.25) and children and underlay get the projection', () => {
    const { getAllByTestId } = render(<BasketballCourt {...base} underlay={<Probe />}><Probe /></BasketballCourt>)
    const texts = getAllByTestId('probe').map((t) => t.textContent)
    expect(texts).toEqual(['26,6.25', '26,6.25'])
  })

  it('contains no hex colors in the component source', () => {
    const src = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'BasketballCourt.tsx'), 'utf8')
    expect(src).not.toMatch(/#[0-9a-fA-F]{6}/)
  })
})

describe('court CSS at 360px', () => {
  const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'viz.css'), 'utf8')
  it('.viz-court is fluid and never clips or overflows', () => {
    const rule = css.match(/^\.viz-court \{[^}]*\}/m)![0]
    expect(rule).toContain('max-width: 100%')
    expect(rule).toContain('min-width: 0')
    expect(css).not.toContain('overflow-x: hidden')
    expect(css).not.toContain('overflow: visible')
  })
  it('11px labels convert to 1.833 ft at 312px content width', () => {
    expect(Math.abs(unitsForPx(11, 52, 312) - 1.833)).toBeLessThan(0.01)
  })
})

describe('useMeasuredWidth', () => {
  function Host({ onWidth }: { onWidth: (w: number) => void }) {
    const ref = useRef<HTMLDivElement>(null)
    onWidth(useMeasuredWidth(ref))
    return <div ref={ref} />
  }
  const stubClientWidth = (w: number) =>
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(w)

  it('returns 480 when clientWidth is 0', () => {
    stubClientWidth(0)
    let w = -1
    render(<Host onWidth={(v) => { w = v }} />)
    expect(w).toBe(480)
  })

  it('returns 312 at a 360px viewport and updates via ResizeObserver, disconnecting on unmount', () => {
    const spy = stubClientWidth(312)
    const disconnect = vi.fn()
    let cb: () => void = () => {}
    class RO {
      constructor(fn: () => void) { cb = fn }
      observe() {}
      disconnect = disconnect
    }
    vi.stubGlobal('ResizeObserver', RO)
    let w = -1
    const { unmount } = render(<Host onWidth={(v) => { w = v }} />)
    expect(w).toBe(312)
    spy.mockReturnValue(500)
    act(() => cb())
    expect(w).toBe(500)
    unmount()
    expect(disconnect).toHaveBeenCalled()
    spy.mockRestore()
  })

  it('tolerates a missing ResizeObserver', () => {
    stubClientWidth(300)
    vi.stubGlobal('ResizeObserver', undefined)
    let w = -1
    render(<Host onWidth={(v) => { w = v }} />)
    expect(w).toBe(300)
  })
})

describe('court focus ring', () => {
  it('uses the dark court ink instead of white on the hardwood', () => {
    const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '../viz.css'), 'utf8')
    const rule = css.match(/([^{}]*)\{[^}]*outline-color:\s*var\(--viz-court-ink\)[^}]*\}/)
    expect(rule).not.toBeNull()
    const selectors = rule![1]
    expect(selectors).toContain('.viz-court .viz-selectable:focus-visible')
    // usePlotSelection marks (NBA zones, hex bins, scatter points) get the same ring.
    expect(selectors).toContain('.viz-court [data-mark-key][tabindex]:focus-visible')
  })

  it('applies the focus ring to usePlotSelection marks, not only .viz-selectable', () => {
    const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), '../viz.css'), 'utf8')
    expect(css).toMatch(/\[data-mark-key\]\[tabindex\]:focus-visible\s*\{[^}]*outline:\s*2px solid/)
  })
})

describe('BasketballCourt interactive mode', () => {
  it('is neither aria-hidden nor an image, so focusable marks stay reachable', () => {
    const { container } = render(<BasketballCourt {...base} interactive><circle tabIndex={0} r="1" /></BasketballCourt>)
    const svg = container.querySelector('svg')!
    expect(svg.hasAttribute('aria-hidden')).toBe(false)
    expect(svg.hasAttribute('role')).toBe(false)
    expect(svg.querySelector('title')).toBeNull()
  })
})
