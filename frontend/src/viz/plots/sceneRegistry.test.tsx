import { describe, it, expect, afterEach, vi } from 'vitest'
import { render, cleanup } from '@testing-library/react'
import { BasketballCourt } from '../surfaces/BasketballCourt'
import { validateSceneSpec, SceneSpecError, type SceneSpec } from '../core/sceneSpec'
import { PRODUCTION_RENDERERS, renderScene, type SceneRenderContext } from './sceneRegistry'
import { ZoneFills, ZoneLabels } from './ZonePlot'
import { ScatterPlot } from './ScatterPlot'
import { HexUnderlay, HexHighlight } from './HexPlot'
import { Annotation } from '../primitives/Annotation'
import { hexbin, annotateHexZones } from './hexbin'

afterEach(cleanup)

const units = { name: 11, value: 13, halo: 3 }
const onHighlight = vi.fn()
const onSelect = vi.fn()
const onHover = vi.fn()
const ctx = (over: Partial<SceneRenderContext> = {}): SceneRenderContext => ({
  highlightKey: null, onHighlight, selectedKey: null, activeKey: null, onSelect, onHover, labelUnits: units,
  renderLegend: (v) => <span data-legend={v}>legend</span>, ...over,
})
const meta = { title: 't', description: 'd' }
// useId differs between renders; normalise generated ids before comparing DOM.
const norm = (h: string) => h.replace(/viz-_[0-9a-z_]+?_-/g, 'ID-')
const via = (spec: SceneSpec, c = ctx()) => {
  const s = renderScene(validateSceneSpec(spec), c)
  return norm(render(<><BasketballCourt {...meta} underlay={s.underlay}>{s.content}</BasketballCourt>{s.external}</>).container.innerHTML)
}
const direct = (el: { underlay?: React.ReactNode; content?: React.ReactNode; external?: React.ReactNode }) =>
  norm(render(<><BasketballCourt {...meta} underlay={el.underlay}>{el.content}</BasketballCourt>{el.external}</>).container.innerHTML)

const cells = [
  { id: 'a', d: 'M0 0L5 0L5 5Z', tone: 'above' as const, opacity: 0.4, label: { x: 1, y: 1, anchor: 'middle' as const, lines: [{ kind: 'name' as const, text: 'A' }] } },
  { id: 'b', d: 'M0 0L5 0L5 9Z', tone: 'below' as const, opacity: 0.2 },
]
const primary = [{ x: 0, y: 10 }, { x: 3, y: 12 }]
const secondary = [{ x: -4, y: 8 }]
const bins = annotateHexZones(hexbin([{ x: 0, y: 10 }, { x: 1, y: 10 }, { x: 8, y: 20 }].map((p) => ({ ...p, made: true }))).bins, new Map())

describe('PRODUCTION_RENDERERS', () => {
  it('has exactly the five production keys', () => {
    expect(Object.keys(PRODUCTION_RENDERERS).sort()).toEqual(['annotation', 'hex', 'legend', 'points', 'zone'])
  })
})

describe('renderScene parity with direct usage', () => {
  it('zone', () => {
    const spec: SceneSpec = { surface: 'basketball', layers: [{ type: 'zone', cells }] }
    const hc = cells.map((c) => ({ ...c, highlighted: c.id === 'b' }))
    const html = via(spec, ctx({ highlightKey: 'b' }))
    cleanup()
    expect(html).toBe(direct({ underlay: <ZoneFills cells={hc} onHighlight={onHighlight} />, content: <ZoneLabels cells={hc} labelUnits={units} /> }))
  })
  it('zone with no highlight flags no cell', () => {
    const spec: SceneSpec = { surface: 'basketball', layers: [{ type: 'zone', cells }] }
    via(spec)
    expect(document.querySelector('.is-highlighted')).toBeNull()
  })
  it('points', () => {
    const html = via({ surface: 'basketball', layers: [{ type: 'points', primary, secondary }] })
    cleanup()
    expect(html).toBe(direct({ content: <ScatterPlot primary={primary} secondary={secondary} /> }))
  })
  it('hex', () => {
    const key = bins[0].key
    const html = via({ surface: 'basketball', layers: [{ type: 'hex', bins, nmax: 5, minSample: 2 }] }, ctx({ activeKey: key, selectedKey: key }))
    cleanup()
    expect(html).toBe(direct({
      underlay: <HexUnderlay bins={bins} nmax={5} minSample={2} selectedKey={key} onSelect={onSelect} onHover={onHover} />,
      content: <HexHighlight bins={bins} nmax={5} activeKey={key} />,
    }))
  })
  it('annotation', () => {
    const html = via({ surface: 'basketball', layers: [{ type: 'annotation', x: 1, y: 2, text: 'hi', dx: 3 }] })
    cleanup()
    expect(html).toBe(direct({ content: <Annotation x={1} y={2} text="hi" dx={3} /> }))
  })
  it('legend uses ctx.renderLegend in the external slot', () => {
    const html = via({ surface: 'basketball', layers: [{ type: 'legend', variant: 'hex', nmax: 4 }] })
    cleanup()
    expect(html).toBe(direct({ external: <span data-legend="hex">legend</span> }))
  })
})

describe('renderScene safety', () => {
  it('renders annotation text as a text node, never markup', () => {
    const text = '<img src=x onerror=alert(1)>'
    via({ surface: 'basketball', layers: [{ type: 'annotation', x: 1, y: 2, text }] })
    expect(document.querySelector('img')).toBeNull()
    expect(document.querySelector('text.viz-annotation')?.textContent).toBe(text)
  })
  it('throws SceneSpecError for a type absent from the map, including prototype keys', () => {
    for (const t of ['density', 'constructor', '__proto__', 'toString']) {
      expect(() => renderScene({ surface: 'basketball', layers: [{ type: t } as never] }, ctx())).toThrow(SceneSpecError)
    }
  })
})
