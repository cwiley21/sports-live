import { describe, it, expect } from 'vitest'
import { validateScene } from './validation'

const base = () => ({
  id: 's1',
  surface: 'football',
  provenance: 'observed',
  title: 'T',
  description: 'D',
  bounds: { xmin: 0, xmax: 53.333, ymin: 0, ymax: 120 },
  layers: [
    {
      id: 'shots',
      type: 'scatter',
      provenance: 'observed',
      items: [{ id: 's1', at: { x: 10, y: 20 }, value: 1, weight: 2 }],
    },
  ],
})

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const mk = (fn: (s: any) => void) => {
  const s = base()
  fn(s)
  return validateScene(s)
}

describe('validateScene', () => {
  it('accepts a valid scene', () => {
    const r = validateScene(base())
    expect(r.ok).toBe(true)
    expect(r.errors).toEqual([])
  })
  it('missing title is an error', () => {
    const r = mk((s) => { s.title = '' })
    expect(r.ok).toBe(false)
    expect(r.errors.join('|')).toMatch(/title/)
  })
  it('missing description is an error', () => {
    const r = mk((s) => { delete s.description })
    expect(r.errors.join('|')).toMatch(/description/)
  })
  it('missing surface is an error', () => {
    const r = mk((s) => { delete s.surface })
    expect(r.errors.join('|')).toMatch(/surface/)
  })
  it('unknown surface is an error', () => {
    const r = mk((s) => { s.surface = 'hockey' })
    expect(r.errors.join('|')).toMatch(/unknown surface "hockey"/)
  })
  it('invalid provenance (scene and layer) is an error', () => {
    expect(mk((s) => { s.provenance = 'guess' }).errors.join('|')).toMatch(/provenance/)
    expect(mk((s) => { s.layers[0].provenance = 'guess' }).errors.join('|')).toMatch(/layer "shots".*provenance/)
  })
  it('duplicate layer id is an error', () => {
    const r = mk((s) => { s.layers.push({ ...s.layers[0] }) })
    expect(r.errors.join('|')).toMatch(/duplicate layer id "shots"/)
  })
  it('duplicate item id is an error', () => {
    const r = mk((s) => { s.layers[0].items.push({ id: 's1', at: { x: 1, y: 1 } }) })
    expect(r.errors.join('|')).toMatch(/duplicate item id "s1"/)
  })
  it('unknown layer type is an error', () => {
    const r = mk((s) => { s.layers[0].type = 'heatmap' })
    expect(r.errors.join('|')).toMatch(/unknown layer type "heatmap"/)
  })
  it('non-finite coordinates and values name layer and item', () => {
    const r = mk((s) => {
      s.layers[0].items[0].at.x = NaN
      s.layers[0].items[0].value = Infinity
      s.layers[0].items[0].weight = NaN
    })
    const msg = r.errors.join('|')
    expect(msg).toMatch(/layer "shots" item "s1": at\.x must be finite \(got NaN\)/)
    expect(msg).toMatch(/value must be finite/)
    expect(msg).toMatch(/weight must be finite/)
  })
  it('non-finite in vectors and zone polygons', () => {
    const r = mk((s) => {
      s.layers = [
        { id: 'v', type: 'vectors', provenance: 'derived', items: [{ id: 'a', from: { x: 1, y: 1 }, to: { x: Infinity, y: 2 } }] },
        { id: 'z', type: 'zones', provenance: 'derived', items: [{ id: 'q', polygon: [{ x: 1, y: NaN }], value: null, count: 1 }] },
      ]
    })
    const msg = r.errors.join('|')
    expect(msg).toMatch(/layer "v" item "a": to\.x/)
    expect(msg).toMatch(/layer "z" item "q": polygon\[0\]\.y/)
  })
  it('negative count is an error', () => {
    const r = mk((s) => {
      s.layers = [{ id: 'z', type: 'zones', provenance: 'derived', items: [{ id: 'q', polygon: [{ x: 1, y: 1 }], value: 0.5, count: -1 }] }]
    })
    expect(r.errors.join('|')).toMatch(/count must be >= 0/)
  })
  it('hexbin radius must be positive', () => {
    const r = mk((s) => { s.layers = [{ id: 'h', type: 'hexbin', provenance: 'derived', radius: 0, items: [] }] })
    expect(r.errors.join('|')).toMatch(/hexbin radius/)
  })
  it('density bandwidth must be positive', () => {
    const r = mk((s) => { s.layers = [{ id: 'd', type: 'density', provenance: 'derived', bandwidth: -2, items: [] }] })
    expect(r.errors.join('|')).toMatch(/density bandwidth/)
  })
  it('invalid marker shape is an error', () => {
    const r = mk((s) => {
      s.layers = [{ id: 'm', type: 'markers', provenance: 'observed', items: [{ id: 'a', at: { x: 1, y: 1 }, shape: 'square' }] }]
    })
    expect(r.errors.join('|')).toMatch(/marker shape "square"/)
  })
  it('null preserved: values stay null and input is unmodified', () => {
    const s = base()
    s.layers[0].items[0] = { id: 's1', at: { x: 10, y: 20 }, value: null, weight: null } as never
    const before = JSON.parse(JSON.stringify(s))
    const r = validateScene(s)
    expect(r.ok).toBe(true)
    expect(s).toEqual(before)
    expect((s.layers[0].items[0] as { value: unknown }).value).toBeNull()
    expect((s.layers[0].items[0] as { weight: unknown }).weight).toBeNull()
  })
  it('exclusions list out-of-bounds items without clamping or failing', () => {
    const s = base()
    s.layers[0].items.push({ id: 'far', at: { x: 999, y: 20 } } as never)
    const before = JSON.parse(JSON.stringify(s))
    const r = validateScene(s)
    expect(r.ok).toBe(true)
    expect(r.exclusions).toEqual([{ layerId: 'shots', itemId: 'far', reason: 'out-of-bounds', point: 'at' }])
    expect(s).toEqual(before)
  })
  it('zone polygon needs at least 3 points', () => {
    const r = mk((s) => {
      s.layers = [{ id: 'z', type: 'zones', provenance: 'derived', items: [{ id: 'q', polygon: [{ x: 1, y: 1 }, { x: 2, y: 2 }], value: 0.5, count: 1 }] }]
    })
    expect(r.errors.join('|')).toMatch(/layer "z" item "q": polygon needs at least 3 points/)
  })
  it('undefined is treated like null for zone value', () => {
    const tri = [{ x: 1, y: 1 }, { x: 2, y: 1 }, { x: 2, y: 2 }]
    const r = mk((s) => {
      s.layers = [{ id: 'z', type: 'zones', provenance: 'derived', items: [{ id: 'q', polygon: tri, count: 1 }, { id: 'r', polygon: tri, value: null, count: 1 }] }]
    })
    expect(r.ok).toBe(true)
    expect(mk((s) => {
      s.layers = [{ id: 'z', type: 'zones', provenance: 'derived', items: [{ id: 'q', polygon: tri, value: NaN, count: 1 }] }]
    }).errors.join('|')).toMatch(/value must be finite or null/)
  })
  it('marker label and group must be strings; vector group too', () => {
    const r = mk((s) => {
      s.layers = [
        { id: 'm', type: 'markers', provenance: 'observed', items: [{ id: 'a', at: { x: 1, y: 1 }, shape: 'dot', label: 5, group: {} }] },
        { id: 'v', type: 'vectors', provenance: 'observed', items: [{ id: 'b', from: { x: 1, y: 1 }, to: { x: 2, y: 2 }, group: 3 }] },
      ]
    })
    const msg = r.errors.join('|')
    expect(msg).toMatch(/layer "m" item "a": label must be a string/)
    expect(msg).toMatch(/layer "m" item "a": group must be a string/)
    expect(msg).toMatch(/layer "v" item "b": group must be a string/)
  })
  it('viewport is validated and drives exclusions when present', () => {
    expect(mk((s) => { s.viewport = { xmin: 0, xmax: NaN, ymin: 0, ymax: 10 } }).errors.join('|')).toMatch(/viewport must have finite/)
    expect(mk((s) => { s.viewport = { xmin: 5, xmax: 5, ymin: 0, ymax: 10 } }).errors.join('|')).toMatch(/viewport must satisfy/)
    const r = mk((s) => { s.viewport = { xmin: 0, xmax: 53.333, ymin: 0, ymax: 10 } })
    expect(r.ok).toBe(true)
    // the item at y=20 is inside bounds but outside the viewport
    expect(r.exclusions).toEqual([{ layerId: 'shots', itemId: 's1', reason: 'out-of-bounds', point: 'at' }])
  })
  it('metrics reject non-finite value, numerator, denominator and sampleSize', () => {
    const r = mk((s) => {
      s.metrics = [{ label: 'EPA', unit: 'pts', value: NaN, numerator: Infinity, denominator: -Infinity, sampleSize: NaN }]
    })
    const msg = r.errors.join('|')
    for (const k of ['value', 'numerator', 'denominator', 'sampleSize']) {
      expect(msg).toMatch(new RegExp(`metric "EPA": ${k} must be finite or null`))
    }
  })
  it('metrics: denominator 0, negative sampleSize, bad label/unit, non-array', () => {
    const msg = mk((s) => {
      s.metrics = [{ label: 'Rate', unit: '%', value: 1, numerator: 1, denominator: 0, sampleSize: -3 }, { label: '', unit: 4 }]
    }).errors.join('|')
    expect(msg).toMatch(/metric "Rate": denominator must not be 0/)
    expect(msg).toMatch(/metric "Rate": sampleSize must be >= 0/)
    expect(msg).toMatch(/metric at index 1: label is required/)
    expect(msg).toMatch(/metric at index 1: unit must be a string/)
    expect(mk((s) => { s.metrics = 'x' }).errors.join('|')).toMatch(/metrics must be an array/)
  })
  it('valid metrics with nulls and undefined pass', () => {
    const r = mk((s) => {
      s.metrics = [{ label: 'A', unit: '%', value: null }, { label: 'B', unit: 'yd', value: 3, numerator: 3, denominator: 4, sampleSize: 4 }]
    })
    expect(r.ok).toBe(true)
  })
  it('duplicate ids are detected after trimming', () => {
    expect(mk((s) => { s.layers[0].items.push({ id: 's1 ', at: { x: 1, y: 1 } }) }).errors.join('|')).toMatch(/duplicate item id/)
    expect(mk((s) => { s.layers.push({ ...s.layers[0], id: 'shots ' }) }).errors.join('|')).toMatch(/duplicate layer id/)
  })
  it('missing ids are named by index and cannot be confused with an id of "#0"', () => {
    const msg = mk((s) => {
      s.layers[0].items.push({ at: { x: 1, y: 1 } })
      s.layers.push({ type: 'scatter', provenance: 'observed', items: [] })
    }).errors.join('|')
    expect(msg).toMatch(/layer "shots" item at index 1: id is required/)
    expect(msg).toMatch(/layer at index 1: id is required/)
    expect(msg).not.toContain('#')
  })
  it('reports every out-of-bounds polygon vertex', () => {
    const r = mk((s) => {
      s.layers = [{ id: 'z', type: 'zones', provenance: 'derived', items: [
        { id: 'q', polygon: [{ x: 1, y: 1 }, { x: 999, y: 1 }, { x: 5, y: 999 }, { x: 5, y: 5 }], value: 1, count: 1 },
      ] }]
    })
    expect(r.ok).toBe(true)
    expect(r.exclusions.map((e) => e.point)).toEqual(['polygon[1]', 'polygon[2]'])
  })
})
