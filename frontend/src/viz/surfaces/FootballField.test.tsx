import { describe, it, expect, afterEach } from 'vitest'
import { render, cleanup } from '@testing-library/react'
import { FootballField } from './FootballField'
import { FIELD_WIDTH_YD, HASH_LEFT_X, HASH_RIGHT_X } from './footballGeometry'
import { createProjection } from '../core/projection'
import { renderedPx } from '../core/text'

afterEach(() => {
  cleanup()
  delete document.documentElement.dataset.theme
})

const base = { title: 'Field', description: 'A football field' }

describe('FootballField', () => {
  it('two instances share no duplicate ids', () => {
    render(
      <div>
        <FootballField {...base} />
        <FootballField {...base} viewport={{ kind: 'local', losY: 50, aheadYd: 20, behindYd: 10 }} />
      </div>,
    )
    const ids = Array.from(document.querySelectorAll('[id]')).map((e) => e.id)
    expect(ids.length).toBeGreaterThanOrEqual(4)
    expect(new Set(ids).size).toBe(ids.length)
  })

  it('has accessible name, description and responsive sizing', () => {
    const { container } = render(<FootballField {...base} />)
    const svg = container.querySelector('svg')!
    expect(svg.getAttribute('role')).toBe('img')
    expect(svg.hasAttribute('aria-label')).toBe(false)
    const titleEl = container.querySelector(`#${svg.getAttribute('aria-labelledby')}`)
    expect(titleEl?.tagName.toLowerCase()).toBe('title')
    expect(titleEl?.textContent).toBe('Field')
    const desc = container.querySelector(`#${svg.getAttribute('aria-describedby')}`)
    expect(desc?.tagName.toLowerCase()).toBe('desc')
    expect(desc?.textContent).toBe('A football field')
    expect(svg.getAttribute('viewBox')).toBeTruthy()
    expect(svg.getAttribute('preserveAspectRatio')).toBe('xMidYMid meet')
    expect(svg.hasAttribute('width')).toBe(false)
    expect(svg.hasAttribute('height')).toBe(false)
    expect(svg.classList.contains('viz-svg')).toBe(true)
  })

  it('toggles numbers and line of scrimmage', () => {
    const a = render(<FootballField {...base} />)
    expect(a.container.querySelectorAll('.viz-yard-number').length).toBeGreaterThan(0)
    expect(a.container.querySelector('.viz-los')).toBeNull()
    a.unmount()
    const b = render(<FootballField {...base} showNumbers={false} losY={40} />)
    expect(b.container.querySelectorAll('.viz-yard-number').length).toBe(0)
    expect(b.container.querySelector('.viz-los')).not.toBeNull()
  })

  it('renders 21 yard lines in full and fewer in a local viewport', () => {
    const full = render(<FootballField {...base} />)
    expect(full.container.querySelectorAll('.viz-yard-line').length).toBe(21)
    full.unmount()
    const local = render(<FootballField {...base} viewport={{ kind: 'local', losY: 50, aheadYd: 10, behindYd: 10 }} />)
    expect(local.container.querySelectorAll('.viz-yard-line').length).toBe(5)
  })

  it('renders children in the content group after the surface group', () => {
    const { container } = render(
      <FootballField {...base}>
        <circle data-testid="c" r="1" />
      </FootballField>,
    )
    const groups = container.querySelectorAll('svg > g')
    expect(groups[0].getAttribute('data-layer')).toBe('surface')
    expect(groups[1].getAttribute('data-layer')).toBe('content')
    expect(groups[1].querySelector('[data-testid="c"]')).not.toBeNull()
    expect(groups[0].classList.contains('viz-surface')).toBe(true)
  })

  it('mirrorX reflects marking positions exactly (mirrored x = W + 2*pad - x)', () => {
    const pad = 10
    const W = FIELD_WIDTH_YD * 10
    const xs = (c: HTMLElement) => Array.from(c.querySelectorAll('.viz-yard-number')).map((e) => Number(e.getAttribute('x')))
    const a = render(<FootballField {...base} padding={pad} />)
    const plain = xs(a.container)
    a.unmount()
    const b = render(<FootballField {...base} padding={pad} mirrorX />)
    const mirrored = xs(b.container)
    expect(plain.length).toBeGreaterThan(0)
    expect(mirrored).toHaveLength(plain.length)
    plain.forEach((x, i) => expect(mirrored[i]).toBeCloseTo(W + 2 * pad - x, 6))
  })

  it('draws end lines only where the viewport reaches the field end', () => {
    const edges = (c: HTMLElement) => Array.from(c.querySelectorAll('.viz-sideline')).map((e) => e.getAttribute('data-edge')).sort()
    const full = render(<FootballField {...base} />)
    expect(edges(full.container)).toEqual(['back', 'front', 'left', 'right'])
    full.unmount()
    const local = render(<FootballField {...base} viewport={{ kind: 'local', losY: 50, aheadYd: 10, behindYd: 10 }} />)
    expect(edges(local.container)).toEqual(['left', 'right'])
  })

  it('label font size renders at >= 11px when the svg is 360px wide', () => {
    const { container } = render(<FootballField {...base} />)
    const svg = container.querySelector('svg')!
    const units = parseFloat(svg.style.getPropertyValue('--viz-label-size'))
    const vbWidth = Number(svg.getAttribute('viewBox')!.split(' ')[2])
    expect(units).toBeGreaterThan(0)
    expect(renderedPx(units, vbWidth, 360)).toBeGreaterThanOrEqual(11 - 0.01)
  })

  it('renders under the light theme without errors', () => {
    document.documentElement.dataset.theme = 'light'
    expect(document.documentElement.getAttribute('data-theme')).toBe('light')
    const { container } = render(<FootballField {...base} showNumbers losY={50} />)
    expect(container.querySelector('svg')).not.toBeNull()
    expect(container.querySelectorAll('.viz-yard-number').length).toBeGreaterThan(0)
    expect(container.querySelector('.viz-los')).not.toBeNull()
  })

  describe('rendered geometry matches the projection', () => {
    // Same inputs FootballField uses: 10 viewBox units per yard plus padding.
    const PAD = 10
    const proj = (opts: { mirrorX?: boolean } = {}) =>
      createProjection({
        bounds: { xmin: 0, xmax: FIELD_WIDTH_YD, ymin: 0, ymax: 120 },
        width: FIELD_WIDTH_YD * 10 + 2 * PAD,
        height: 1200 + 2 * PAD,
        padding: PAD,
        ...opts,
      })
    const num = (el: Element, a: string) => Number(el.getAttribute(a))

    it('hash marks sit at 23.583 and 29.75 yd from the left sideline', () => {
      expect(HASH_LEFT_X).toBeCloseTo(23.583, 3)
      expect(HASH_RIGHT_X).toBeCloseTo(29.75, 3)
      const p = proj()
      const { container } = render(<FootballField {...base} padding={PAD} />)
      const hashes = Array.from(container.querySelectorAll('.viz-hash'))
      expect(hashes).toHaveLength(101 * 2) // every yard from goal line to goal line, both columns
      const centers = new Set(hashes.map((h) => ((num(h, 'x1') + num(h, 'x2')) / 2).toFixed(6)))
      expect(Array.from(centers).sort()).toEqual([
        p.project(23.583333333333332, 0).px.toFixed(6),
        p.project(29.75, 0).px.toFixed(6),
      ].sort())
      // ticks are horizontal and 2 ft (2/3 yd) long
      for (const h of hashes) {
        expect(num(h, 'y1')).toBeCloseTo(num(h, 'y2'), 9)
        expect(Math.abs(num(h, 'x2') - num(h, 'x1'))).toBeCloseTo(p.scale * (2 / 3), 6)
      }
      // rows land on projected yard positions
      const ys = new Set(hashes.map((h) => num(h, 'y1').toFixed(6)))
      expect(ys.has(p.project(0, 10).py.toFixed(6))).toBe(true)
      expect(ys.has(p.project(0, 110).py.toFixed(6))).toBe(true)
    })

    it('end zones span y 0-10 and 110-120 across the full width', () => {
      const p = proj()
      const { container } = render(<FootballField {...base} padding={PAD} />)
      const rects = Array.from(container.querySelectorAll('.viz-endzone'))
      expect(rects).toHaveLength(2)
      const x0 = p.project(0, 0).px
      const x1 = p.project(FIELD_WIDTH_YD, 0).px
      const expected = [
        { top: p.project(0, 10).py, bottom: p.project(0, 0).py },
        { top: p.project(0, 120).py, bottom: p.project(0, 110).py },
      ]
      const sorted = [...rects].sort((a, b) => num(b, 'y') - num(a, 'y')) // y 0-10 is lowest on screen
      sorted.forEach((r, i) => {
        expect(num(r, 'x')).toBeCloseTo(x0, 6)
        expect(num(r, 'width')).toBeCloseTo(x1 - x0, 6)
        expect(num(r, 'y')).toBeCloseTo(expected[i].top, 6)
        expect(num(r, 'y') + num(r, 'height')).toBeCloseTo(expected[i].bottom, 6)
        expect(num(r, 'height')).toBeCloseTo(p.scale * 10, 6)
      })
    })

    it('sidelines and end lines are drawn at the projected field edges', () => {
      const p = proj()
      const { container } = render(<FootballField {...base} padding={PAD} />)
      const edge = (name: string) => container.querySelector(`.viz-sideline[data-edge="${name}"]`)!
      const left = edge('left')
      const right = edge('right')
      expect(num(left, 'x1')).toBeCloseTo(p.project(0, 0).px, 6)
      expect(num(left, 'x2')).toBeCloseTo(p.project(0, 0).px, 6)
      expect(num(right, 'x1')).toBeCloseTo(p.project(FIELD_WIDTH_YD, 0).px, 6)
      for (const l of [left, right]) {
        expect(Math.min(num(l, 'y1'), num(l, 'y2'))).toBeCloseTo(p.project(0, 120).py, 6)
        expect(Math.max(num(l, 'y1'), num(l, 'y2'))).toBeCloseTo(p.project(0, 0).py, 6)
      }
      expect(num(edge('back'), 'y1')).toBeCloseTo(p.project(0, 0).py, 6)
      expect(num(edge('front'), 'y1')).toBeCloseTo(p.project(0, 120).py, 6)
    })

    it('line of scrimmage is drawn at the projected losY, across the full width', () => {
      for (const mirrorX of [false, true]) {
        const p = proj({ mirrorX })
        const { container, unmount } = render(<FootballField {...base} padding={PAD} losY={35} mirrorX={mirrorX} />)
        const los = container.querySelector('.viz-los')!
        expect(num(los, 'y1')).toBeCloseTo(p.project(0, 35).py, 6)
        expect(num(los, 'y2')).toBeCloseTo(p.project(0, 35).py, 6)
        expect(num(los, 'x1')).toBeCloseTo(p.project(0, 35).px, 6)
        expect(num(los, 'x2')).toBeCloseTo(p.project(FIELD_WIDTH_YD, 35).px, 6)
        unmount()
      }
    })

    it('local viewport geometry follows the cropped projection', () => {
      const bounds = { xmin: 0, xmax: FIELD_WIDTH_YD, ymin: 40, ymax: 70 }
      const p = createProjection({
        bounds,
        width: FIELD_WIDTH_YD * 10 + 2 * PAD,
        height: 300 + 2 * PAD,
        padding: PAD,
      })
      const { container } = render(
        <FootballField {...base} padding={PAD} losY={55} viewport={{ kind: 'local', losY: 55, aheadYd: 15, behindYd: 15 }} />,
      )
      expect(container.querySelectorAll('.viz-endzone')).toHaveLength(0)
      expect(num(container.querySelector('.viz-los')!, 'y1')).toBeCloseTo(p.project(0, 55).py, 6)
      const hashXs = new Set(Array.from(container.querySelectorAll('.viz-hash')).map((h) => ((num(h, 'x1') + num(h, 'x2')) / 2).toFixed(6)))
      expect(hashXs.size).toBe(2)
    })
  })
})

describe('FootballField landscape', () => {
  const base = { title: 'Field', description: 'A football field' }
  const num = (e: Element, a: string) => Number(e.getAttribute(a))

  it('has a rotated viewBox and no width/height attributes', () => {
    const { container } = render(<FootballField {...base} orientation="landscape" />)
    const svg = container.querySelector('svg')!
    const [, , w, h] = svg.getAttribute('viewBox')!.split(' ').map(Number)
    expect(w).toBeCloseTo(1220, 6)
    expect(h).toBeCloseTo(1600 / 3 + 20, 6)
    expect(svg.hasAttribute('width')).toBe(false)
    expect(svg.hasAttribute('height')).toBe(false)
  })

  it('portrait is the default and unchanged', () => {
    const a = render(<FootballField {...base} />).container.innerHTML
    cleanup()
    const b = render(<FootballField {...base} orientation="portrait" />).container.innerHTML
    const norm = (h: string) => h.replace(/(id|aria-labelledby|aria-describedby)="[^"]*"/g, '').replace(/url\([^)]*\)/g, '')
    expect(norm(b)).toBe(norm(a))
  })

  it('puts end zones left and right, yard lines vertical and hashes horizontal at the right coordinates', () => {
    const { container } = render(<FootballField {...base} orientation="landscape" />)
    const zones = Array.from(container.querySelectorAll('.viz-endzone'))
    expect(zones).toHaveLength(2)
    const xs = zones.map((z) => num(z, 'x')).sort((a, b) => a - b)
    expect(xs[0]).toBeCloseTo(10, 6)
    expect(xs[1]).toBeCloseTo(1110, 6)
    for (const z of zones) {
      expect(num(z, 'width')).toBeCloseTo(100, 6)
      expect(num(z, 'height')).toBeCloseTo(1600 / 3, 6)
    }
    const lines = Array.from(container.querySelectorAll('.viz-yard-line'))
    expect(lines).toHaveLength(21)
    for (const l of lines) expect(num(l, 'x1')).toBeCloseTo(num(l, 'x2'), 6)
    const hashes = Array.from(container.querySelectorAll('.viz-hash'))
    // Hash ticks run along world x, so on a landscape field they are short vertical ticks centred on the hash row.
    const ys = new Set(hashes.map((h) => Math.round(((num(h, 'y1') + num(h, 'y2')) / 2) * 100) / 100))
    expect(ys.has(Math.round((10 + HASH_LEFT_X * 10) * 100) / 100)).toBe(true)
    expect(ys.has(Math.round((10 + HASH_RIGHT_X * 10) * 100) / 100)).toBe(true)
    for (const h of hashes) expect(num(h, 'x1')).toBeCloseTo(num(h, 'x2'), 6)
  })

  it('keeps yard numbers upright and readable (no rotate transform)', () => {
    const { container } = render(<FootballField {...base} orientation="landscape" />)
    const nums = container.querySelectorAll('.viz-yard-number')
    expect(nums.length).toBeGreaterThan(0)
    expect(container.innerHTML).not.toMatch(/rotate\(/)
  })

  it('supports a lateral crop in a local viewport', () => {
    const { container } = render(
      <FootballField {...base} viewport={{ kind: 'local', losY: 60, aheadYd: 15, behindYd: 8, lateralYd: 20 }} padding={0} />,
    )
    expect(container.querySelector('svg')!.getAttribute('viewBox')).toBe('0 0 400 230')
  })
})

describe('FootballField summaryId', () => {
  it('points aria-describedby at the internal desc by default', () => {
    const { container } = render(<FootballField {...base} />)
    const svg = container.querySelector('svg')!
    const desc = container.querySelector('desc')!
    expect(svg.getAttribute('aria-describedby')).toBe(desc.id)
  })

  it('points at a visible summary when summaryId is given and keeps desc', () => {
    const { container } = render(
      <div>
        <FootballField {...base} summaryId="s1" />
        <p id="s1">Summary text</p>
      </div>,
    )
    expect(container.querySelector('svg')!.getAttribute('aria-describedby')).toBe('s1')
    const el = document.getElementById('s1')!
    expect(el.tagName).toBe('P')
    expect(el.textContent).toBe('Summary text')
    expect(container.querySelector('desc')).not.toBeNull()
  })

  it('role is group when interactive and img otherwise', () => {
    const a = render(<FootballField {...base} summaryId="s1" />)
    expect(a.container.querySelector('svg')!.getAttribute('role')).toBe('img')
    a.unmount()
    const b = render(<FootballField {...base} interactive summaryId="s1" />)
    expect(b.container.querySelector('svg')!.getAttribute('role')).toBe('group')
  })
})

