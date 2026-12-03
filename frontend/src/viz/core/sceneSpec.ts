// Scene spec: the plain-data description of a registry scene (REG-01). Pure, no React, no DOM.
//
// Naming note: the layer type names here (zone, points, hex, annotation, legend) are a different namespace
// from the `Layer` union in ./types and the LayerStack render buckets. The two are not interchangeable.
//
// A spec holds geometry, tone and text only. Interaction state (highlight, selection, hover, callbacks)
// and measured widths are never part of it.
import type { AnnotatedHexBin } from '../plots/hexbin'
import type { ZoneCell } from '../plots/ZonePlot'
import { isFiniteNum, isRec, nonEmptyStr } from './validation'

export const PRODUCTION_SURFACES = ['basketball'] as const
export const PRODUCTION_LAYER_TYPES = ['zone', 'points', 'hex', 'annotation', 'legend'] as const

export type SpecSurface = (typeof PRODUCTION_SURFACES)[number]
export type ProductionLayerType = (typeof PRODUCTION_LAYER_TYPES)[number]

/** A zone cell without interaction state. */
export type ZoneSpecCell = Omit<ZoneCell, 'highlighted'>
export interface SpecPoint {
  x: number
  y: number
  made?: boolean
}

export interface ZoneLayerSpec {
  type: 'zone'
  cells: ZoneSpecCell[]
}
export interface PointsLayerSpec {
  type: 'points'
  primary: SpecPoint[]
  secondary: SpecPoint[]
}
export interface HexLayerSpec {
  type: 'hex'
  bins: AnnotatedHexBin[]
  nmax: number
  minSample: number
}
export interface AnnotationLayerSpec {
  type: 'annotation'
  x: number
  y: number
  text: string
  dx?: number
  dy?: number
}
export interface LegendLayerSpec {
  type: 'legend'
  variant: 'zones' | 'points' | 'hex'
  nmax?: number
}
export type LayerSpec = ZoneLayerSpec | PointsLayerSpec | HexLayerSpec | AnnotationLayerSpec | LegendLayerSpec

export interface SceneSpec {
  surface: SpecSurface
  layers: LayerSpec[]
}

export interface SceneSpecErrorDetail {
  layerIndex: number | null
  type: string | null
  field: string
  allowed: readonly string[] | null
}

export class SceneSpecError extends Error {
  readonly detail: SceneSpecErrorDetail
  constructor(message: string, detail: SceneSpecErrorDetail) {
    super(message)
    this.name = 'SceneSpecError'
    this.detail = detail
  }
}

/** Extra per-type validators (for example a dev registry adding a type). Receive the raw layer. */
export type ExtraLayerValidatorFn = (layer: Record<string, unknown>, layerIndex: number) => void
/** A bare function, or `{ keys, validate }` so the framework rejects unknown keys the same way as production types. */
export type ExtraLayerValidators = Record<string, ExtraLayerValidatorFn | { keys: readonly string[]; validate: ExtraLayerValidatorFn }>

const ZONE_LINE_KINDS = ['name', 'value', 'delta', 'sample'] as const
const ANCHORS = ['start', 'middle', 'end'] as const
const TONES = ['above', 'below'] as const
const LEGEND_VARIANTS = ['zones', 'points', 'hex'] as const
// Explicit SVG path allowlist: commands M L H V C S Q T A Z (either case), digits, '.', '+', '-', ',', 'e'/'E', whitespace.
const PATH_RE = /^[MLHVCSQTAZmlhvcsqtaz0-9.,+\-eE\s]+$/

const show = (v: unknown): string => {
  if (v === undefined) return 'undefined'
  if (typeof v === 'number') return String(v)
  try {
    return JSON.stringify(v) ?? String(v)
  } catch {
    return String(v)
  }
}

export function validateSceneSpec(input: unknown, extraValidators?: ExtraLayerValidators): SceneSpec {
  const extras = extraValidators ?? {}
  // An extra must add a type, never silently redefine a production one.
  for (const k of Object.keys(extras)) {
    if ((PRODUCTION_LAYER_TYPES as readonly string[]).includes(k)) {
      throw new SceneSpecError(`extra validator for "${k}" would redefine a production layer type`, { layerIndex: null, type: k, field: 'extraValidators', allowed: null })
    }
  }
  const allowedTypes: string[] = [...PRODUCTION_LAYER_TYPES, ...Object.keys(extras)]

  let ctx: { layerIndex: number | null; type: string | null } = { layerIndex: null, type: null }
  const fail = (field: string, problem: string, received: unknown, allowed: readonly string[] | null = null): never => {
    const where = ctx.layerIndex === null ? 'scene spec' : `layer ${ctx.layerIndex} (type ${show(ctx.type)})`
    const rec = ` (received ${show(received)})`
    const al = allowed ? `; allowed: ${allowed.join(', ')}` : ''
    throw new SceneSpecError(`${where}: field "${field}" ${problem}${rec}${al}`, {
      layerIndex: ctx.layerIndex,
      type: ctx.type,
      field,
      allowed,
    })
  }
  const checkKeys = (o: Record<string, unknown>, allowed: readonly string[], prefix = ''): void => {
    for (const k of Object.keys(o)) {
      if (!allowed.includes(k)) fail(prefix + k, 'is not an allowed key', o[k], allowed)
    }
  }
  const num = (o: Record<string, unknown>, k: string, prefix = ''): number => {
    const v = o[k]
    if (!isFiniteNum(v)) fail(prefix + k, 'must be a finite number', v)
    return v as number
  }
  const oneOf = (v: unknown, field: string, list: readonly string[]): void => {
    if (typeof v !== 'string' || !list.includes(v)) fail(field, 'has an unsupported value', v, list)
  }

  if (!isRec(input)) return fail('spec', 'must be an object', input)
  const spec = input
  checkKeys(spec, ['surface', 'layers'])
  if (typeof spec.surface !== 'string' || !(PRODUCTION_SURFACES as readonly string[]).includes(spec.surface)) {
    fail('surface', 'is not a supported surface', spec.surface, PRODUCTION_SURFACES)
  }
  if (!Array.isArray(spec.layers)) return fail('layers', 'must be an array', spec.layers)

  const points = (layer: Record<string, unknown>, field: 'primary' | 'secondary'): void => {
    const arr = layer[field]
    if (!Array.isArray(arr)) return fail(field, 'must be an array', arr)
    arr.forEach((p, i) => {
      const pre = `${field}[${i}].`
      if (!isRec(p)) return fail(`${field}[${i}]`, 'must be an object', p)
      checkKeys(p, ['x', 'y', 'made'], pre)
      num(p, 'x', pre)
      num(p, 'y', pre)
      if (p.made !== undefined && typeof p.made !== 'boolean') fail(pre + 'made', 'must be a boolean', p.made)
    })
  }

  const zoneCell = (c: unknown, i: number): void => {
    const pre = `cells[${i}].`
    if (!isRec(c)) return fail(`cells[${i}]`, 'must be an object', c)
    checkKeys(c, ['id', 'd', 'evenOdd', 'tone', 'opacity', 'label'], pre)
    if (!nonEmptyStr(c.id)) fail(pre + 'id', 'must be a non-empty string', c.id)
    if (typeof c.d !== 'string' || !PATH_RE.test(c.d)) fail(pre + 'd', 'must be SVG path data using only path characters', c.d)
    if (c.evenOdd !== undefined && typeof c.evenOdd !== 'boolean') fail(pre + 'evenOdd', 'must be a boolean', c.evenOdd)
    oneOf(c.tone, pre + 'tone', TONES)
    if (!isFiniteNum(c.opacity) || c.opacity < 0 || c.opacity > 1) fail(pre + 'opacity', 'must be a finite number from 0 to 1', c.opacity)
    if (c.label === undefined) return
    const lp = pre + 'label.'
    const l = c.label
    if (!isRec(l)) return fail(pre + 'label', 'must be an object', l)
    checkKeys(l, ['x', 'y', 'anchor', 'lines', 'leader'], lp)
    num(l, 'x', lp)
    num(l, 'y', lp)
    oneOf(l.anchor, lp + 'anchor', ANCHORS)
    if (!Array.isArray(l.lines)) return fail(lp + 'lines', 'must be an array', l.lines)
    l.lines.forEach((ln, k) => {
      const lnp = `${lp}lines[${k}].`
      if (!isRec(ln)) return fail(`${lp}lines[${k}]`, 'must be an object', ln)
      checkKeys(ln, ['kind', 'text', 'italic'], lnp)
      oneOf(ln.kind, lnp + 'kind', ZONE_LINE_KINDS)
      if (typeof ln.text !== 'string') fail(lnp + 'text', 'must be a string', ln.text)
      if (ln.italic !== undefined && typeof ln.italic !== 'boolean') fail(lnp + 'italic', 'must be a boolean', ln.italic)
    })
    if (l.leader !== undefined) {
      const ld = l.leader
      if (!isRec(ld)) return fail(lp + 'leader', 'must be an object', ld)
      checkKeys(ld, ['x1', 'y1', 'x2', 'y2'], lp + 'leader.')
      for (const k of ['x1', 'y1', 'x2', 'y2']) num(ld, k, lp + 'leader.')
    }
  }

  spec.layers.forEach((layer: unknown, index: number) => {
    ctx = { layerIndex: index, type: null }
    if (!isRec(layer)) return fail('layer', 'must be an object', layer)
    ctx.type = typeof layer.type === 'string' ? layer.type : null
    const t = layer.type
    if (typeof t !== 'string' || !allowedTypes.includes(t)) return fail('type', 'is not a supported layer type', t, allowedTypes)

    if (Object.prototype.hasOwnProperty.call(extras, t)) {
      const extra = extras[t]
      if (typeof extra === 'function') extra(layer, index)
      else {
        checkKeys(layer, extra.keys)
        extra.validate(layer, index)
      }
      return
    }
    switch (t) {
      case 'zone':
        checkKeys(layer, ['type', 'cells'])
        if (!Array.isArray(layer.cells)) return fail('cells', 'must be an array', layer.cells)
        layer.cells.forEach(zoneCell)
        {
          const seen = new Set<unknown>()
          layer.cells.forEach((c, i) => {
            const id = (c as Record<string, unknown>).id
            if (seen.has(id)) fail(`cells[${i}].id`, 'must be unique within the layer', id)
            seen.add(id)
          })
        }
        break
      case 'points':
        checkKeys(layer, ['type', 'primary', 'secondary'])
        points(layer, 'primary')
        points(layer, 'secondary')
        break
      case 'hex':
        checkKeys(layer, ['type', 'bins', 'nmax', 'minSample'])
        if (!Array.isArray(layer.bins)) return fail('bins', 'must be an array', layer.bins)
        const binKeys = new Set<string>()
        layer.bins.forEach((b, i) => {
          // The renderers read key (React key, data-key, selection), center and fga.
          if (isRec(b) && !nonEmptyStr(b.key)) fail(`bins[${i}].key`, 'must be a non-empty string', b.key)
          if (isRec(b) && binKeys.has(b.key as string)) fail(`bins[${i}].key`, 'must be unique within the layer', b.key)
          if (isRec(b)) binKeys.add(b.key as string)
          if (!isRec(b) || !isRec(b.center) || !isFiniteNum(b.center.x) || !isFiniteNum(b.center.y) || !isFiniteNum(b.fga)) {
            fail(`bins[${i}]`, 'must be a bin with finite center and fga', b)
          }
        })
        // An empty hex view legitimately has nmax 0; with any bin the shared maximum must be above 0.
        if (!isFiniteNum(layer.nmax) || layer.nmax < 0 || (layer.nmax === 0 && layer.bins.length > 0)) {
          fail('nmax', layer.bins.length > 0 ? 'must be a finite number greater than 0' : 'must be a finite number of at least 0', layer.nmax)
        }
        if (!Number.isInteger(layer.minSample) || (layer.minSample as number) < 0) fail('minSample', 'must be a non-negative integer', layer.minSample)
        break
      case 'annotation':
        checkKeys(layer, ['type', 'x', 'y', 'text', 'dx', 'dy'])
        num(layer, 'x')
        num(layer, 'y')
        if (typeof layer.text !== 'string') fail('text', 'must be a string', layer.text)
        for (const k of ['dx', 'dy']) if (layer[k] !== undefined) num(layer, k)
        break
      case 'legend':
        checkKeys(layer, ['type', 'variant', 'nmax'])
        oneOf(layer.variant, 'variant', LEGEND_VARIANTS)
        // The legend clamps its own top value to at least 1, so 0 (an empty hex view) is allowed.
        if (layer.nmax !== undefined && (!isFiniteNum(layer.nmax) || layer.nmax < 0)) fail('nmax', 'must be a finite number of at least 0', layer.nmax)
        break
    }
  })
  return input as unknown as SceneSpec
}
