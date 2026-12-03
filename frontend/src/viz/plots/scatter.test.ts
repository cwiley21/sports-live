import { describe, it, expect } from 'vitest'
import { prepareScatter } from './scatter'

const b = { xmin: -10, xmax: 10, ymin: 0, ymax: 20 }

describe('prepareScatter', () => {
  it('dropped counts non-finite and out-of-bounds points', () => {
    const items = [{ x: 0, y: 5 }, { x: NaN, y: 5 }, { x: 1, y: Infinity }, { x: 11, y: 5 }, { x: 0, y: -1 }]
    const { kept, dropped } = prepareScatter(items, b)
    expect(kept).toHaveLength(1)
    expect(dropped).toBe(4)
  })

  it('edges are inclusive and points are not clamped', () => {
    const items = [{ x: -10, y: 0 }, { x: 10, y: 20 }, { x: 10.5, y: 3 }]
    const { kept, dropped } = prepareScatter(items, b)
    expect(kept).toEqual([{ x: -10, y: 0 }, { x: 10, y: 20 }])
    expect(dropped).toBe(1)
  })

  it('kept order is preserved and no cap applies', () => {
    const items = Array.from({ length: 5000 }, (_, i) => ({ x: (i % 20) - 10, y: i % 20, i }))
    const { kept } = prepareScatter(items, b)
    expect(kept).toHaveLength(5000)
    expect(kept.map((k) => k.i)).toEqual(items.map((k) => k.i))
  })
})
