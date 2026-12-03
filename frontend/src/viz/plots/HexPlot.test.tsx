import { describe, it, expect, afterEach, vi } from 'vitest'
import { render, cleanup, fireEvent } from '@testing-library/react'
import { BasketballCourt } from '../surfaces/BasketballCourt'
import { HexUnderlay, HexHighlight } from './HexPlot'
import { hexbin, type HexBin } from './hexbin'

afterEach(cleanup)

const pts = [
  { x: 0, y: 6, made: true },
  { x: 0.2, y: 6.1, made: false },
  { x: 8, y: 14, made: true },
  { x: -10, y: 20, made: false },
  { x: -10.1, y: 20.1, made: true },
  { x: -10.2, y: 20.2, made: true },
]
const bins: HexBin[] = hexbin(pts).bins
const court = (underlay: React.ReactNode, children?: React.ReactNode) => (
  <BasketballCourt title="t" description="d" underlay={underlay}>
    {children}
  </BasketballCourt>
)

describe('HexUnderlay', () => {
  it('draws one six-vertex path per bin and none for an empty list', () => {
    const { container } = render(court(<HexUnderlay bins={bins} nmax={3} minSample={2} />))
    const paths = container.querySelectorAll('path.viz-hex')
    expect(paths).toHaveLength(bins.length)
    paths.forEach((p) => {
      expect(p.getAttribute('d')).not.toMatch(/NaN/)
      expect((p.getAttribute('d')!.match(/,/g) ?? []).length).toBe(6)
    })
    cleanup()
    const empty = render(court(<HexUnderlay bins={[]} nmax={1} minSample={2} />))
    expect(empty.container.querySelectorAll('path.viz-hex')).toHaveLength(0)
  })

  it('outlines bins under the minimum sample dashed and keeps them', () => {
    const { container } = render(court(<HexUnderlay bins={bins} nmax={3} minSample={3} />))
    for (const b of bins) {
      const el = container.querySelector(`path[data-key="${b.key}"]`)!
      expect(el.classList.contains('viz-hex--small')).toBe(b.fga < 3)
    }
    expect(container.querySelectorAll('path.viz-hex--small').length).toBeGreaterThan(0)
  })

  it('clips with a unique id per instance', () => {
    const { container } = render(
      <div>
        {court(<HexUnderlay bins={bins} nmax={3} minSample={2} />)}
        {court(<HexUnderlay bins={bins} nmax={3} minSample={2} />)}
      </div>,
    )
    const clips = container.querySelectorAll('clipPath')
    expect(clips).toHaveLength(2)
    expect(clips[0].id).not.toBe(clips[1].id)
    const groups = container.querySelectorAll('g[clip-path]')
    expect(groups[0].getAttribute('clip-path')).toBe(`url(#${clips[0].id})`)
    expect(clips[0].id).toMatch(/^viz-[A-Za-z0-9_-]+$/)
  })

  it('hex paths are not tab stops and carry no text', () => {
    const { container } = render(court(<HexUnderlay bins={bins} nmax={3} minSample={2} />))
    container.querySelectorAll('path.viz-hex').forEach((p) => {
      expect(p.hasAttribute('tabindex')).toBe(false)
    })
    expect(container.querySelector('.viz-hex-layer text')).toBeNull()
  })

  it('click selects, clicking the selected key clears, hover reports and clears', () => {
    const onSelect = vi.fn()
    const onHover = vi.fn()
    const key = bins[0].key
    const { container, rerender } = render(
      court(<HexUnderlay bins={bins} nmax={3} minSample={2} onSelect={onSelect} onHover={onHover} />),
    )
    const el = () => container.querySelector(`path[data-key="${key}"]`)!
    fireEvent.click(el())
    expect(onSelect).toHaveBeenLastCalledWith(key)
    fireEvent.mouseEnter(el())
    expect(onHover).toHaveBeenLastCalledWith(key)
    fireEvent.mouseLeave(el())
    expect(onHover).toHaveBeenLastCalledWith(null)
    rerender(
      court(<HexUnderlay bins={bins} nmax={3} minSample={2} onSelect={onSelect} selectedKey={key} />),
    )
    fireEvent.click(el())
    expect(onSelect).toHaveBeenLastCalledWith(null)
  })

  it('skips bins with non-finite geometry instead of emitting NaN', () => {
    const bad: HexBin = { ...bins[0], key: 'bad', center: { x: NaN, y: 3 } }
    const { container } = render(court(<HexUnderlay bins={[bad, ...bins]} nmax={3} minSample={2} />))
    expect(container.querySelector('path[data-key="bad"]')).toBeNull()
  })
})

describe('HexHighlight', () => {
  it('draws one outline for the active key only', () => {
    const { container } = render(court(null, <HexHighlight bins={bins} nmax={3} activeKey={bins[1].key} />))
    const outlines = container.querySelectorAll('path.viz-hex-outline')
    expect(outlines).toHaveLength(1)
    expect(outlines[0].getAttribute('data-key')).toBe(bins[1].key)
  })
  it('draws nothing for null or unknown keys', () => {
    const a = render(court(null, <HexHighlight bins={bins} nmax={3} activeKey={null} />))
    expect(a.container.querySelector('.viz-hex-outline')).toBeNull()
    cleanup()
    const b = render(court(null, <HexHighlight bins={bins} nmax={3} activeKey="nope" />))
    expect(b.container.querySelector('.viz-hex-outline')).toBeNull()
  })
})
