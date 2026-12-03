import { describe, it, expect } from 'vitest'
import { createProjection, clientToWorld, worldMatrix } from './projection'

const bounds = { xmin: 0, xmax: 53.333, ymin: 0, ymax: 120 }

describe('projection', () => {
  it('round-trip unproject(project(p)) equals p', () => {
    for (const mirrorX of [false, true]) {
      const p = createProjection({ bounds, width: 400, height: 900, padding: 10, mirrorX })
      for (let x = 0; x <= 53; x += 7.3) {
        for (let y = 0; y <= 120; y += 11.1) {
          const { px, py } = p.project(x, y)
          const q = p.unproject(px, py)
          expect(Math.abs(q.x - x)).toBeLessThan(1e-9)
          expect(Math.abs(q.y - y)).toBeLessThan(1e-9)
        }
      }
    }
  })
  it('corners map to padded viewport corners with y flipped once', () => {
    const b = { xmin: 0, xmax: 100, ymin: 0, ymax: 50 }
    const p = createProjection({ bounds: b, width: 220, height: 120, padding: { top: 10, right: 10, bottom: 10, left: 10 } })
    const tl = p.project(0, 50)
    const br = p.project(100, 0)
    expect(tl.px).toBeCloseTo(10)
    expect(tl.py).toBeCloseTo(10)
    expect(br.px).toBeCloseTo(210)
    expect(br.py).toBeCloseTo(110)
  })
  it('equal length world segments project to equal length', () => {
    const p = createProjection({ bounds, width: 500, height: 300 })
    const h0 = p.project(5, 20)
    const h1 = p.project(15, 20)
    const v1 = p.project(5, 30)
    expect(Math.hypot(h1.px - h0.px, h1.py - h0.py)).toBeCloseTo(Math.hypot(v1.px - h0.px, v1.py - h0.py), 9)
  })
  it('mirror reflects x about the bounds center (no crop)', () => {
    const a = createProjection({ bounds, width: 400, height: 900 })
    const m = createProjection({ bounds, width: 400, height: 900, mirrorX: true })
    expect(m.project(10, 5).px).toBeCloseTo(a.project(53.333 - 10, 5).px, 9)
    expect(m.project(10, 5).py).toBeCloseTo(a.project(10, 5).py, 9)
  })
  it('mirror with crop reflects about the crop center and round-trips', () => {
    const crop = { xmin: 10, xmax: 30, ymin: 20, ymax: 60 }
    const opts = { bounds, width: 300, height: 500, padding: 12, crop }
    const a = createProjection(opts)
    const m = createProjection({ ...opts, mirrorX: true })
    // crop center x is 20: x maps to 40 - x, y is unaffected
    for (const [x, y] of [[10, 25], [15, 40], [20, 60], [30, 20], [12.5, 33]]) {
      expect(m.project(x, y).px).toBeCloseTo(a.project(40 - x, y).px, 9)
      expect(m.project(x, y).py).toBeCloseTo(a.project(x, y).py, 9)
      const back = m.unproject(m.project(x, y).px, m.project(x, y).py)
      expect(back.x).toBeCloseTo(x, 9)
      expect(back.y).toBeCloseTo(y, 9)
    }
    // the crop edges swap sides, so the visible region does not move
    expect(m.project(10, 40).px).toBeCloseTo(a.project(30, 40).px, 9)
    expect(m.project(30, 40).px).toBeCloseTo(a.project(10, 40).px, 9)
  })
  it('degenerate or non-finite bounds and sizes throw', () => {
    const w = 100
    const h = 100
    expect(() => createProjection({ bounds: { xmin: 1, xmax: 1, ymin: 0, ymax: 1 }, width: w, height: h })).toThrow(/degenerate/)
    expect(() => createProjection({ bounds: { xmin: 0, xmax: 1, ymin: 2, ymax: 1 }, width: w, height: h })).toThrow(/degenerate/)
    expect(() => createProjection({ bounds: { xmin: NaN, xmax: 1, ymin: 0, ymax: 1 }, width: w, height: h })).toThrow(/finite/)
    expect(() => createProjection({ bounds: { xmin: 0, xmax: Infinity, ymin: 0, ymax: 1 }, width: w, height: h })).toThrow(/finite/)
    expect(() => createProjection({ bounds, width: 0, height: h })).toThrow(/width and height/)
    expect(() => createProjection({ bounds, width: w, height: -1 })).toThrow(/width and height/)
  })
  it('padding shrinks the drawable area uniformly', () => {
    const a = createProjection({ bounds, width: 400, height: 900 })
    const b = createProjection({ bounds, width: 400, height: 900, padding: 20 })
    expect(b.scale).toBeLessThan(a.scale)
    expect(() => createProjection({ bounds, width: 40, height: 40, padding: 20 })).toThrow(/no drawable area/)
  })
  it('crop restricts bounds to a sub-rectangle', () => {
    const p = createProjection({ bounds, width: 100, height: 100, crop: { xmin: 10, xmax: 20, ymin: 30, ymax: 40 } })
    const tl = p.project(10, 40)
    expect(tl.px).toBeCloseTo(0)
    expect(tl.py).toBeCloseTo(0)
    expect(() =>
      createProjection({ bounds, width: 100, height: 100, crop: { xmin: -5, xmax: 20, ymin: 30, ymax: 40 } }),
    ).toThrow(/within bounds/)
  })
  it('clientToWorld inverse maps client point to world', () => {
    const p = createProjection({ bounds, width: 400, height: 900 })
    const target = p.project(20, 60)
    // translate(+100, +50) CTM, so its inverse subtracts (100, 50)
    const svg = {
      getScreenCTM: () => ({ inverse: () => ({ a: 1, b: 0, c: 0, d: 1, e: -100, f: -50 }) }),
    } as unknown as SVGSVGElement
    const w = clientToWorld(svg, target.px + 100, target.py + 50, p)
    expect(w!.x).toBeCloseTo(20, 9)
    expect(w!.y).toBeCloseTo(60, 9)
  })
  it('clientToWorld singular CTM returns null instead of throwing', () => {
    const p = createProjection({ bounds, width: 400, height: 900 })
    const throwing = { getScreenCTM: () => ({ inverse: () => { throw new Error('singular') } }) } as unknown as SVGSVGElement
    expect(clientToWorld(throwing, 1, 2, p)).toBeNull()
    const nan = { getScreenCTM: () => ({ inverse: () => ({ a: NaN, b: 0, c: 0, d: 1, e: 0, f: 0 }) }) } as unknown as SVGSVGElement
    expect(clientToWorld(nan, 1, 2, p)).toBeNull()
  })
  it('clientToWorld null CTM returns null', () => {
    const p = createProjection({ bounds, width: 400, height: 900 })
    const svg = { getScreenCTM: () => null } as unknown as SVGSVGElement
    expect(clientToWorld(svg, 1, 2, p)).toBeNull()
  })
})

describe('projection landscape', () => {
  const full = { xmin: 0, xmax: 160 / 3, ymin: 0, ymax: 120 }
  // viewBox 1220 x 553.33 = 120 x 53.33 yd at 10 units/yd plus 10 padding
  const opts = { bounds: full, width: 1220, height: 1600 / 3 + 20, padding: 10, orientation: 'landscape' as const }

  it('maps the four corners: length runs left to right, x runs top to bottom, uniform scale', () => {
    const p = createProjection(opts)
    expect(p.scale).toBeCloseTo(10, 9)
    expect(p.project(0, 0)).toEqual({ px: 10, py: 10 })
    const br = p.project(160 / 3, 120)
    expect(br.px).toBeCloseTo(1210, 9)
    expect(br.py).toBeCloseTo(1600 / 3 + 10, 9)
    expect(p.project(0, 120).px).toBeCloseTo(1210, 9)
    expect(p.project(0, 120).py).toBeCloseTo(10, 9)
    expect(p.project(160 / 3, 0).px).toBeCloseTo(10, 9)
    expect(p.project(160 / 3, 0).py).toBeCloseTo(1600 / 3 + 10, 9)
  })

  it('round-trips, with and without mirrorX and a crop', () => {
    for (const extra of [{}, { mirrorX: true }, { crop: { xmin: 6, xmax: 46, ymin: 52, ymax: 75 }, width: 400, height: 230, padding: 0 }]) {
      const p = createProjection({ ...opts, ...extra })
      for (const [x, y] of [[10, 55], [26.6, 60], [40, 70], [20, 53]]) {
        const { px, py } = p.project(x, y)
        const q = p.unproject(px, py)
        expect(q.x).toBeCloseTo(x, 9)
        expect(q.y).toBeCloseTo(y, 9)
      }
    }
  })

  it('is a rotation, not a reflection: increasing y moves right, increasing x moves down', () => {
    const p = createProjection(opts)
    expect(p.project(20, 61).px).toBeGreaterThan(p.project(20, 60).px)
    expect(p.project(21, 60).py).toBeGreaterThan(p.project(20, 60).py)
  })

  it('fits a uniform scale when the box is not the natural aspect', () => {
    const p = createProjection({ ...opts, width: 600, height: 600 })
    expect(p.scale).toBeCloseTo((600 - 20) / 120, 9)
  })
})


describe('flipY and worldMatrix', () => {
  const b = { xmin: -25, xmax: 25, ymin: -5, ymax: 42 }
  const variants = [
    { name: 'plain', o: {} },
    { name: 'flipY', o: { flipY: true } },
    { name: 'flipY+pad+mirror', o: { flipY: true, mirrorX: true, padding: 12 } },
    { name: 'flipY+crop', o: { flipY: true, crop: { xmin: -20, xmax: 20, ymin: 0, ymax: 30 } } },
  ]
  for (const v of variants) {
    it(`flipY round trip: ${v.name}`, () => {
      const p = createProjection({ bounds: b, width: 500, height: 470, ...v.o })
      for (let x = -20; x <= 20; x += 6.1) {
        for (let y = 0; y <= 30; y += 4.7) {
          const { px, py } = p.project(x, y)
          const q = p.unproject(px, py)
          expect(Math.abs(q.x - x)).toBeLessThan(1e-9)
          expect(Math.abs(q.y - y)).toBeLessThan(1e-9)
        }
      }
    })
  }
  it('flipY puts world ymin at the top and keeps +x to the right', () => {
    const p = createProjection({ bounds: b, width: 500, height: 470, flipY: true })
    expect(p.project(0, -5).py).toBeLessThan(p.project(0, 42).py)
    expect(p.project(1, 0).px).toBeGreaterThan(p.project(0, 0).px)
    expect(p.project(0, -5).py).toBeCloseTo(p.offsetY)
  })
  it('flipY with landscape throws', () => {
    expect(() => createProjection({ bounds: b, width: 500, height: 470, flipY: true, orientation: 'landscape' })).toThrow(/flipY/)
  })
  it('worldMatrix equals project for all variants', () => {
    const all = [...variants.map((v) => v.o), { orientation: 'landscape' as const }, { mirrorX: true }]
    for (const o of all) {
      const p = createProjection({ bounds: b, width: 500, height: 470, ...o })
      const m = worldMatrix(p).match(/matrix\((.+)\)/)![1].split(' ').map(Number)
      const [a, bb, c, d, e, f] = m
      for (const [x, y] of [[0, 0], [3, 7], [-12, 30]]) {
        const { px, py } = p.project(x, y)
        expect(a * x + c * y + e).toBeCloseTo(px, 9)
        expect(bb * x + d * y + f).toBeCloseTo(py, 9)
      }
    }
  })
})
