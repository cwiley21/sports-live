// Scene validation (spec section 5). Collects ALL errors; never mutates or clamps input.
//
// Exclusion semantics: an item with any point outside the visible region is
// excluded from rendering and reported in `exclusions` (not an error). The
// visible region is `scene.viewport` when present, else `scene.bounds`. A zone
// polygon is excluded whole, but EVERY offending vertex is reported (one entry
// per point, named in `point`). Input is never clamped.
//
// Missing numbers: undefined and null both mean "missing" everywhere (scatter
// value/weight, zone value, metric fields); any other value must be finite.
import type { ValidationResult } from './types'

const SURFACES = ['football', 'basketball', 'baseball', 'strike-zone']
const PROVENANCE = ['observed', 'derived', 'illustrative']
const LAYER_TYPES = ['markers', 'vectors', 'scatter', 'zones', 'hexbin', 'density']
const SHAPES = ['circle', 'cross', 'dot']

type Rec = Record<string, unknown>
export const isRec = (v: unknown): v is Rec => typeof v === 'object' && v !== null && !Array.isArray(v)
export const isFiniteNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v)
const isOptNum = (v: unknown): boolean => v === null || v === undefined || isFiniteNum(v)
export const nonEmptyStr = (v: unknown): v is string => typeof v === 'string' && v.trim().length > 0

type Box = { xmin: number; xmax: number; ymin: number; ymax: number }

/** Parse a bounds-like value; returns the box, or a description of the problem. */
function parseBox(b: unknown): Box | string {
  if (!isRec(b) || !isFiniteNum(b.xmin) || !isFiniteNum(b.xmax) || !isFiniteNum(b.ymin) || !isFiniteNum(b.ymax)) {
    return 'must have finite xmin, xmax, ymin, ymax'
  }
  if (b.xmax <= b.xmin || b.ymax <= b.ymin) return 'must satisfy xmax > xmin and ymax > ymin'
  return { xmin: b.xmin, xmax: b.xmax, ymin: b.ymin, ymax: b.ymax }
}

/** Validate a loosely typed scene. `ok` is false only when errors exist; exclusions alone keep ok true. */
export function validateScene(input: unknown): ValidationResult {
  const errors: string[] = []
  const exclusions: ValidationResult['exclusions'] = []
  const result = (): ValidationResult => ({ ok: errors.length === 0, errors, exclusions })

  if (!isRec(input)) {
    errors.push('scene must be an object')
    return result()
  }
  const scene = input

  if (!nonEmptyStr(scene.id)) errors.push('scene: id is required (non-empty string)')
  if (!nonEmptyStr(scene.title)) errors.push('scene: title is required (non-empty string)')
  if (!nonEmptyStr(scene.description)) errors.push('scene: description is required (non-empty string)')
  if (scene.surface === undefined || scene.surface === null || scene.surface === '') {
    errors.push('scene: surface is required')
  } else if (!SURFACES.includes(scene.surface as string)) {
    errors.push(`scene: unknown surface "${String(scene.surface)}" (expected one of ${SURFACES.join(', ')})`)
  }
  if (!PROVENANCE.includes(scene.provenance as string)) {
    errors.push(`scene: invalid provenance "${String(scene.provenance)}" (expected ${PROVENANCE.join(', ')})`)
  }

  // Bounds, and the optional viewport. Exclusions are judged against the viewport when present.
  let region: Box | null = null
  const pb = parseBox(scene.bounds)
  if (typeof pb === 'string') errors.push(`scene: bounds ${pb}`)
  else region = pb
  if (scene.viewport !== undefined && scene.viewport !== null) {
    const pv = parseBox(scene.viewport)
    if (typeof pv === 'string') errors.push(`scene: viewport ${pv}`)
    else region = pv
  }

  // Metrics.
  if (scene.metrics !== undefined && scene.metrics !== null) {
    if (!Array.isArray(scene.metrics)) {
      errors.push('scene: metrics must be an array')
    } else {
      scene.metrics.forEach((m: unknown, mi: number) => {
        if (!isRec(m)) {
          errors.push(`metric at index ${mi}: must be an object`)
          return
        }
        const w = nonEmptyStr(m.label) ? `metric "${m.label}"` : `metric at index ${mi}`
        if (!nonEmptyStr(m.label)) errors.push(`${w}: label is required (non-empty string)`)
        if (typeof m.unit !== 'string') errors.push(`${w}: unit must be a string (got ${String(m.unit)})`)
        for (const k of ['value', 'numerator', 'denominator', 'sampleSize'] as const) {
          if (!isOptNum(m[k])) errors.push(`${w}: ${k} must be finite or null (got ${String(m[k])})`)
        }
        if (m.denominator === 0) errors.push(`${w}: denominator must not be 0`)
        if (isFiniteNum(m.sampleSize) && m.sampleSize < 0) errors.push(`${w}: sampleSize must be >= 0 (got ${m.sampleSize})`)
      })
    }
  }

  if (!Array.isArray(scene.layers)) {
    errors.push('scene: layers must be an array')
    return result()
  }

  // Ids compare trim-normalized ("a" and "a " collide). A missing id is named by
  // index, unquoted, so it cannot be confused with a real id such as "#0".
  const layerIds = new Set<string>()
  for (let li = 0; li < scene.layers.length; li++) {
    const layer = scene.layers[li]
    if (!isRec(layer)) {
      errors.push(`layer at index ${li}: must be an object`)
      continue
    }
    const lid = nonEmptyStr(layer.id) ? layer.id : `(index ${li})`
    const lname = nonEmptyStr(layer.id) ? `layer "${lid}"` : `layer at index ${li}`
    if (!nonEmptyStr(layer.id)) errors.push(`${lname}: id is required (non-empty string)`)
    else if (layerIds.has(layer.id.trim())) errors.push(`duplicate layer id "${layer.id}"`)
    else layerIds.add(layer.id.trim())

    if (!PROVENANCE.includes(layer.provenance as string)) {
      errors.push(`${lname}: invalid provenance "${String(layer.provenance)}"`)
    }
    const type = layer.type
    if (!LAYER_TYPES.includes(type as string)) {
      errors.push(`${lname}: unknown layer type "${String(type)}"`)
      continue
    }
    if (type === 'hexbin' && !(isFiniteNum(layer.radius) && layer.radius > 0)) {
      errors.push(`${lname}: hexbin radius must be a finite number > 0 (got ${String(layer.radius)})`)
    }
    if (type === 'density' && !(isFiniteNum(layer.bandwidth) && layer.bandwidth > 0)) {
      errors.push(`${lname}: density bandwidth must be a finite number > 0 (got ${String(layer.bandwidth)})`)
    }
    if (!Array.isArray(layer.items)) {
      errors.push(`${lname}: items must be an array`)
      continue
    }

    const itemIds = new Set<string>()
    for (let ii = 0; ii < layer.items.length; ii++) {
      const item = layer.items[ii]
      if (!isRec(item)) {
        errors.push(`${lname} item at index ${ii}: must be an object`)
        continue
      }
      const iid = nonEmptyStr(item.id) ? item.id : `(index ${ii})`
      const where = `${lname} ${nonEmptyStr(item.id) ? `item "${iid}"` : `item at index ${ii}`}`
      if (!nonEmptyStr(item.id)) errors.push(`${where}: id is required (non-empty string)`)
      else if (itemIds.has(item.id.trim())) errors.push(`${lname}: duplicate item id "${item.id}"`)
      else itemIds.add(item.id.trim())

      const outOfBounds: string[] = []
      const checkPoint = (p: unknown, name: string) => {
        if (!isRec(p) || !isFiniteNum(p.x) || !isFiniteNum(p.y)) {
          const px = isRec(p) ? p.x : undefined
          const py = isRec(p) ? p.y : undefined
          if (!isFiniteNum(px)) errors.push(`${where}: ${name}.x must be finite (got ${String(px)})`)
          if (!isFiniteNum(py)) errors.push(`${where}: ${name}.y must be finite (got ${String(py)})`)
          return
        }
        if (region && (p.x < region.xmin || p.x > region.xmax || p.y < region.ymin || p.y > region.ymax)) {
          outOfBounds.push(name)
        }
      }
      const checkOptNum = (v: unknown, name: string) => {
        if (!isOptNum(v)) errors.push(`${where}: ${name} must be finite or null (got ${String(v)})`)
      }
      const checkOptStr = (v: unknown, name: string) => {
        if (v !== null && v !== undefined && typeof v !== 'string') {
          errors.push(`${where}: ${name} must be a string (got ${String(v)})`)
        }
      }

      switch (type) {
        case 'markers':
          checkPoint(item.at, 'at')
          if (!SHAPES.includes(item.shape as string)) {
            errors.push(`${where}: invalid marker shape "${String(item.shape)}" (expected circle, cross, dot)`)
          }
          checkOptStr(item.label, 'label')
          checkOptStr(item.group, 'group')
          break
        case 'vectors':
          checkPoint(item.from, 'from')
          checkPoint(item.to, 'to')
          checkOptStr(item.group, 'group')
          break
        case 'scatter':
        case 'hexbin':
        case 'density':
          checkPoint(item.at, 'at')
          checkOptNum(item.value, 'value')
          checkOptNum(item.weight, 'weight')
          break
        case 'zones': {
          if (!Array.isArray(item.polygon)) {
            errors.push(`${where}: polygon must be an array of points`)
          } else {
            if (item.polygon.length < 3) {
              errors.push(`${where}: polygon needs at least 3 points (got ${item.polygon.length})`)
            }
            item.polygon.forEach((pt, k) => checkPoint(pt, `polygon[${k}]`))
          }
          checkOptNum(item.value, 'value')
          if (!isFiniteNum(item.count)) errors.push(`${where}: count must be finite (got ${String(item.count)})`)
          else if (item.count < 0) errors.push(`${where}: count must be >= 0 (got ${item.count})`)
          break
        }
      }
      for (const point of outOfBounds) exclusions.push({ layerId: lid, itemId: iid, reason: 'out-of-bounds', point })
    }
  }

  return result()
}
