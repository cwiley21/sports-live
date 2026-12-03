// Uniform-scale world -> SVG projection (spec section 4).
// All projected outputs are in viewBox units (SVG user space), not CSS pixels.
// y is flipped exactly once (ymax at the top). Degenerate input throws.
import type { Bounds, Padding, Point, ProjectionOptions } from './types'

export interface Projection {
  scale: number
  offsetX: number
  offsetY: number
  viewBox: string
  project(x: number, y: number): { px: number; py: number }
  unproject(px: number, py: number): Point
}

function checkBounds(b: Bounds, name: string): void {
  const vals = [b?.xmin, b?.xmax, b?.ymin, b?.ymax]
  if (!vals.every((v) => typeof v === 'number' && Number.isFinite(v))) {
    throw new Error(`${name} must have finite xmin/xmax/ymin/ymax (got ${JSON.stringify(b)})`)
  }
  if (b.xmax <= b.xmin) throw new Error(`${name} is degenerate: xmax (${b.xmax}) must be greater than xmin (${b.xmin})`)
  if (b.ymax <= b.ymin) throw new Error(`${name} is degenerate: ymax (${b.ymax}) must be greater than ymin (${b.ymin})`)
}

function normPadding(p: number | Padding | undefined): Padding {
  const pad: Padding =
    typeof p === 'number'
      ? { top: p, right: p, bottom: p, left: p }
      : (p ?? { top: 0, right: 0, bottom: 0, left: 0 })
  for (const k of ['top', 'right', 'bottom', 'left'] as const) {
    if (!Number.isFinite(pad[k]) || pad[k] < 0) throw new Error(`padding.${k} must be a finite number >= 0 (got ${pad[k]})`)
  }
  return pad
}

export function createProjection(opts: ProjectionOptions): Projection {
  const { bounds, width, height, crop, mirrorX = false, orientation = 'portrait', flipY = false } = opts
  const landscape = orientation === 'landscape'
  if (flipY && landscape) throw new Error('flipY is only supported for portrait orientation')
  checkBounds(bounds, 'bounds')
  if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) {
    throw new Error(`width and height must be finite and > 0 (got ${width} x ${height})`)
  }
  let eff = bounds
  if (crop) {
    checkBounds(crop, 'crop')
    if (crop.xmin < bounds.xmin || crop.xmax > bounds.xmax || crop.ymin < bounds.ymin || crop.ymax > bounds.ymax) {
      throw new Error('crop must lie within bounds')
    }
    eff = crop
  }
  const pad = normPadding(opts.padding)
  const W = width - pad.left - pad.right
  const H = height - pad.top - pad.bottom
  if (!(W > 0) || !(H > 0)) throw new Error(`padding leaves no drawable area (${W} x ${H})`)

  const dx = eff.xmax - eff.xmin
  const dy = eff.ymax - eff.ymin
  // Landscape swaps the axes: screen width spans world y, screen height spans world x.
  const spanX = landscape ? dy : dx
  const spanY = landscape ? dx : dy
  const scale = Math.min(W / spanX, H / spanY)
  const offsetX = pad.left + (W - scale * spanX) / 2
  const offsetY = pad.top + (H - scale * spanY) / 2
  // Mirror reflects about the center of the effective (cropped) extent.
  const flipSum = eff.xmin + eff.xmax

  return {
    scale,
    offsetX,
    offsetY,
    viewBox: `0 0 ${width} ${height}`,
    project(x, y) {
      const xx = mirrorX ? flipSum - x : x
      if (landscape) return { px: offsetX + scale * (y - eff.ymin), py: offsetY + scale * (xx - eff.xmin) }
      return {
        px: offsetX + scale * (xx - eff.xmin),
        py: offsetY + scale * (flipY ? y - eff.ymin : eff.ymax - y),
      }
    },
    unproject(px, py) {
      if (landscape) {
        const xl = eff.xmin + (py - offsetY) / scale
        return { x: mirrorX ? flipSum - xl : xl, y: eff.ymin + (px - offsetX) / scale }
      }
      const xx = eff.xmin + (px - offsetX) / scale
      const yy = flipY ? eff.ymin + (py - offsetY) / scale : eff.ymax - (py - offsetY) / scale
      return { x: mirrorX ? flipSum - xx : xx, y: yy }
    },
  }
}

/**
 * SVG `matrix(a b c d e f)` equal to the projection's (affine) world -> viewBox
 * map, so world-space path strings (feet) can be drawn inside one `<g transform>`.
 */
export function worldMatrix(p: Pick<Projection, 'project'>): string {
  const o = p.project(0, 0)
  const ex = p.project(1, 0)
  const ey = p.project(0, 1)
  return `matrix(${ex.px - o.px} ${ex.py - o.py} ${ey.px - o.px} ${ey.py - o.py} ${o.px} ${o.py})`
}

/** Convert pointer client coordinates to world coordinates; null if the SVG has no screen CTM. */
export function clientToWorld(
  svg: SVGSVGElement,
  clientX: number,
  clientY: number,
  projection: Pick<Projection, 'unproject'>,
): Point | null {
  const ctm = svg.getScreenCTM()
  if (!ctm) return null
  // A singular CTM (e.g. display:none or zero size) cannot be inverted; inverse() throws.
  let inv: DOMMatrix
  try {
    inv = ctm.inverse()
  } catch {
    return null
  }
  // Apply the inverse matrix directly (no deprecated createSVGPoint, no DOMPoint dependency).
  const lx = inv.a * clientX + inv.c * clientY + inv.e
  const ly = inv.b * clientX + inv.d * clientY + inv.f
  if (!Number.isFinite(lx) || !Number.isFinite(ly)) return null
  return projection.unproject(lx, ly)
}
