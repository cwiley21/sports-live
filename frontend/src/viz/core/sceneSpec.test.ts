import { describe, it, expect } from 'vitest'
import { NBA_ZONE_SHAPES } from '../presets/nbaShotChart'
import { SceneSpecError, validateSceneSpec } from './sceneSpec'

const cell = (over: Record<string, unknown> = {}) => ({
  id: 'Mid-Range',
  d: 'M0 0 L10 0 L10 10 Z',
  tone: 'above',
  opacity: 0.4,
  label: { x: 1, y: 2, anchor: 'middle', lines: [{ kind: 'name', text: 'Mid' }] },
  ...over,
})
const bin = { key: 'a', q: 0, r: 0, fga: 3, made: 1, fgPct: 0.3, center: { x: 0, y: 5 }, zone: null, leaguePct: null, deltaPts: null, small: true }
const L = {
  zone: { type: 'zone', cells: [cell()] },
  points: { type: 'points', primary: [{ x: 1, y: 2 }], secondary: [{ x: 3, y: 4, made: false }] },
  hex: { type: 'hex', bins: [bin], nmax: 12, minSample: 20 },
  annotation: { type: 'annotation', x: 1, y: 2, text: 'hi', dx: 1, dy: 2 },
  legend: { type: 'legend', variant: 'hex', nmax: 12 },
}
const spec = (layer: unknown, surface = 'basketball') => ({ surface, layers: [layer] })
const detail = (input: unknown, extras?: Parameters<typeof validateSceneSpec>[1]) => {
  try {
    validateSceneSpec(input, extras)
  } catch (e) {
    expect(e).toBeInstanceOf(SceneSpecError)
    expect((e as Error).name).toBe('SceneSpecError')
    return { msg: (e as SceneSpecError).message, d: (e as SceneSpecError).detail }
  }
  throw new Error('expected SceneSpecError')
}
const TYPES = ['zone', 'points', 'hex', 'annotation', 'legend']

describe('validateSceneSpec', () => {
  it('accepts a valid spec of each layer type and returns the same object', () => {
    for (const layer of Object.values(L)) {
      const s = spec(layer)
      expect(validateSceneSpec(s)).toBe(s)
    }
  })

  it('rejects a non-object spec and non-array layers', () => {
    expect(detail(null).d).toMatchObject({ layerIndex: null, field: 'spec' })
    expect(detail({ surface: 'basketball', layers: {} }).d).toMatchObject({ layerIndex: null, field: 'layers' })
  })

  it('rejects an unknown surface, naming the allowed list; surface errors come first', () => {
    const { msg, d } = detail({ surface: 'football', layers: 'x' })
    expect(d).toMatchObject({ field: 'surface', allowed: ['basketball'] })
    expect(msg).toContain('football')
  })

  it('rejects unknown layer types and density, listing exactly the production types', () => {
    const r = detail(spec({ type: 'bogus' }))
    expect(r.d).toMatchObject({ layerIndex: 0, type: 'bogus', field: 'type' })
    expect(r.d.allowed).toEqual(TYPES)
    const dens = detail(spec({ type: 'density' }))
    expect(dens.d.allowed).toEqual(['zone', 'points', 'hex', 'annotation', 'legend'])
    expect(dens.d.allowed).not.toContain('density')
    expect(dens.msg).toContain('layer 0')
  })

  it('a dev extra validator can add a type without changing the production list', () => {
    let called = -1
    const extras = { density: (_l: Record<string, unknown>, i: number) => void (called = i) }
    validateSceneSpec(spec({ type: 'density' }), extras)
    expect(called).toBe(0)
    expect(detail(spec({ type: 'zzz' }), extras).d.allowed).toEqual([...TYPES, 'density'])
    expect(detail(spec({ type: 'density' })).d.allowed).toEqual(TYPES)
  })

  it('accepts exponent notation (E and +) in path data, still rejecting script text', () => {
    expect(() => validateSceneSpec(spec({ type: 'zone', cells: [cell({ d: 'M1E+2 0 L1.5e-3 4E1 Z' })] }))).not.toThrow()
    expect(detail(spec({ type: 'zone', cells: [cell({ d: 'M0 0 x' })] })).d.field).toBe('cells[0].d')
  })

  it('rejects unknown top-level keys', () => {
    expect(detail({ surface: 'basketball', layers: [], extra: 1 }).d).toMatchObject({ layerIndex: null, field: 'extra' })
  })

  it('rejects duplicate zone cell ids, naming the second one', () => {
    expect(detail(spec({ type: 'zone', cells: [cell(), cell()] })).d).toMatchObject({ type: 'zone', field: 'cells[1].id' })
  })

  it('rejects an extra validator that redefines a production type', () => {
    const r = detail(spec(L.legend), { legend: () => undefined })
    expect(r.d).toMatchObject({ field: 'extraValidators', type: 'legend' })
  })

  it('applies checkKeys to an extra declared with keys', () => {
    const extras = { density: { keys: ['type', 'points'], validate: () => undefined } }
    expect(() => validateSceneSpec(spec({ type: 'density', points: [] }), extras)).not.toThrow()
    expect(detail(spec({ type: 'density', points: [], onClick: 1 }), extras).d).toMatchObject({ type: 'density', field: 'onClick' })
  })

  it('rejects a layer that is not an object, with its index', () => {
    const r = detail({ surface: 'basketball', layers: [L.legend, 5] })
    expect(r.d).toMatchObject({ layerIndex: 1, field: 'layer' })
  })

  it('stops at the first failing layer', () => {
    const r = detail({ surface: 'basketball', layers: [{ type: 'bogus' }, { type: 'nope' }] })
    expect(r.d.layerIndex).toBe(0)
  })

  describe('zone', () => {
    const bad = (over: Record<string, unknown>) => detail(spec({ type: 'zone', cells: [cell(over)] }))
    it('rejects an empty id', () => expect(bad({ id: '' }).d).toMatchObject({ layerIndex: 0, type: 'zone', field: 'cells[0].id' }))
    it('rejects path data outside the allowlist', () => {
      for (const d of ['M0 0 <script>', 'M0 0 L1 1 x', 'javascript:alert(1)', '', 5]) {
        expect(bad({ d }).d.field).toBe('cells[0].d')
      }
    })
    it('rejects bad opacity', () => {
      for (const opacity of [Number.NaN, Infinity, -0.1, 1.1, '0.5']) expect(bad({ opacity }).d.field).toBe('cells[0].opacity')
    })
    it('rejects an unknown tone with allowed values', () => {
      expect(bad({ tone: 'mid' }).d).toMatchObject({ field: 'cells[0].tone', allowed: ['above', 'below'] })
    })
    it('rejects a bad line kind and non-string text', () => {
      const lab = (lines: unknown[]) => ({ x: 1, y: 2, anchor: 'middle', lines })
      expect(bad({ label: lab([{ kind: 'bogus', text: 'a' }]) }).d).toMatchObject({
        field: 'cells[0].label.lines[0].kind',
        allowed: ['name', 'value', 'delta', 'sample'],
      })
      expect(bad({ label: lab([{ kind: 'name', text: 4 }]) }).d.field).toBe('cells[0].label.lines[0].text')
    })
    it('rejects the highlighted flag as an extra key', () => {
      expect(bad({ highlighted: true }).d.field).toBe('cells[0].highlighted')
    })
    it('accepts every NBA_ZONE_SHAPES path unchanged', () => {
      for (const s of NBA_ZONE_SHAPES) {
        expect(() => validateSceneSpec(spec({ type: 'zone', cells: [cell({ d: s.d })] }))).not.toThrow()
      }
    })
  })

  describe('points', () => {
    it('rejects non-array primary and secondary', () => {
      expect(detail(spec({ type: 'points', primary: 1, secondary: [] })).d).toMatchObject({ type: 'points', field: 'primary' })
      expect(detail(spec({ type: 'points', primary: [], secondary: null })).d.field).toBe('secondary')
    })
    it('rejects non-finite x or y', () => {
      expect(detail(spec({ type: 'points', primary: [{ x: Number.NaN, y: 1 }], secondary: [] })).d.field).toBe('primary[0].x')
      expect(detail(spec({ type: 'points', primary: [], secondary: [{ x: 1, y: Infinity }] })).d.field).toBe('secondary[0].y')
    })
  })

  describe('legend nmax', () => {
    it('allows 0 (empty hex view) and rejects negative and non-finite', () => {
      expect(() => validateSceneSpec(spec({ type: 'legend', variant: 'hex', nmax: 0 }))).not.toThrow()
      for (const nmax of [-1, Number.NaN, Infinity]) expect(detail(spec({ type: 'legend', variant: 'hex', nmax })).d).toMatchObject({ type: 'legend', field: 'nmax' })
    })
  })

  describe('hex', () => {
    const bad = (over: Record<string, unknown>) => detail(spec({ ...L.hex, ...over }))
    it('rejects nmax of 0, negative, NaN and a string with no coercion', () => {
      for (const nmax of [0, -1, Number.NaN, '12']) expect(bad({ nmax }).d).toMatchObject({ type: 'hex', field: 'nmax' })
    })
    it('accepts nmax 0 only when there are no bins; non-finite stays an error', () => {
      expect(() => validateSceneSpec(spec({ ...L.hex, bins: [], nmax: 0 }))).not.toThrow()
      expect(bad({ bins: [], nmax: -1 }).d.field).toBe('nmax')
      expect(bad({ bins: [], nmax: Number.NaN }).d.field).toBe('nmax')
      expect(bad({ bins: [], nmax: Infinity }).d.field).toBe('nmax')
    })
    it('rejects a non-integer minSample', () => {
      expect(bad({ minSample: 2.5 }).d.field).toBe('minSample')
      expect(bad({ minSample: '20' }).d.field).toBe('minSample')
    })
    it('rejects an empty, missing or duplicate bin key', () => {
      expect(bad({ bins: [{ ...bin, key: '' }] }).d.field).toBe('bins[0].key')
      expect(bad({ bins: [{ ...bin, key: undefined }] }).d.field).toBe('bins[0].key')
      expect(bad({ bins: [bin, { ...bin }] }).d.field).toBe('bins[1].key')
      expect(() => validateSceneSpec(spec({ ...L.hex, bins: [bin, { ...bin, key: 'b' }] }))).not.toThrow()
    })
    it('rejects non-array bins', () => expect(bad({ bins: {} }).d.field).toBe('bins'))
  })

  describe('annotation', () => {
    const bad = (over: Record<string, unknown>) => detail(spec({ ...L.annotation, ...over }))
    it('rejects non-string text', () => expect(bad({ text: 3 }).d.field).toBe('text'))
    it('rejects non-finite x, y, dx, dy', () => {
      for (const f of ['x', 'y', 'dx', 'dy']) expect(bad({ [f]: Number.NaN }).d.field).toBe(f)
    })
  })

  describe('legend', () => {
    it('rejects an unknown variant', () => {
      expect(detail(spec({ type: 'legend', variant: 'bars' })).d).toMatchObject({ field: 'variant', allowed: ['zones', 'points', 'hex'] })
    })
  })

  it('rejects unknown extra keys, naming the key', () => {
    const r = detail(spec({ ...L.legend, onClick: 'x' }))
    expect(r.d).toMatchObject({ layerIndex: 0, type: 'legend', field: 'onClick' })
    expect(r.msg).toContain('onClick')
    expect(detail(spec({ ...L.legend, ['__proto__x']: 1 })).d.field).toBe('__proto__x')
  })

  it('never coerces or evaluates strings', () => {
    expect(detail(spec({ ...L.annotation, x: '1' })).d.field).toBe('x')
    expect(detail(spec({ ...L.annotation, x: 'alert(1)' })).d.field).toBe('x')
  })
})
