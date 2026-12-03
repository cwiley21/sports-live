import { describe, it, expect } from 'vitest'
import { placeTooltip } from './placeTooltip'
import type { Rect } from './usePlotSelection'

const fig: Rect = { left: 100, top: 50, width: 400, height: 300 }
const size = { width: 120, height: 40 }

const rel = (mark: Rect): Rect => ({ ...mark, left: mark.left + fig.left, top: mark.top + fig.top })
const overlaps = (a: Rect, b: Rect) =>
  a.left < b.left + b.width && a.left + a.width > b.left && a.top < b.top + b.height && a.top + a.height > b.top

describe('placeTooltip', () => {
  it('puts the tooltip above a mid-figure mark, centred', () => {
    const mark = { left: 200, top: 150, width: 10, height: 10 }
    const p = placeTooltip(rel(mark), fig, size)
    expect(p.side).toBe('above')
    expect(p.y).toBe(mark.top - size.height - 8)
    expect(p.x).toBe(mark.left + 5 - size.width / 2)
  })

  it('flips below near the figure top', () => {
    const mark = { left: 200, top: 20, width: 10, height: 10 }
    const p = placeTooltip(rel(mark), fig, size)
    expect(p.side).toBe('below')
    expect(p.y).toBe(mark.top + mark.height + 8)
  })

  it('clamps x inside the figure at both edges', () => {
    for (const left of [0, 390]) {
      const p = placeTooltip(rel({ left, top: 150, width: 10, height: 10 }), fig, size)
      expect(p.x).toBeGreaterThanOrEqual(0)
      expect(p.x + size.width).toBeLessThanOrEqual(fig.width)
    }
  })

  it('falls back to a side edge when neither above nor below fits', () => {
    const short: Rect = { left: 0, top: 0, width: 300, height: 60 }
    const mark = { left: 50, top: 25, width: 10, height: 10 }
    const p = placeTooltip(mark, short, size)
    expect(['left', 'right']).toContain(p.side)
    expect(overlaps({ left: p.x, top: p.y, width: size.width, height: size.height }, mark)).toBe(false)
  })

  it('never covers the mark across a grid of marks and figure sizes', () => {
    const figures: Rect[] = [fig, { left: 0, top: 0, width: 300, height: 60 }, { left: 0, top: 0, width: 150, height: 120 }]
    for (const f of figures) {
      for (let x = 0; x <= f.width - 10; x += 25) {
        for (let y = 0; y <= f.height - 10; y += 20) {
          const mark = { left: f.left + x, top: f.top + y, width: 10, height: 10 }
          const p = placeTooltip(mark, f, size)
          const tip = { left: p.x + f.left, top: p.y + f.top, width: size.width, height: size.height }
          expect(overlaps(tip, mark)).toBe(false)
        }
      }
    }
  })
})
