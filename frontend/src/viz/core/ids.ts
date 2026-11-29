// SVG id helpers. Ids must be safe inside url(#...) references.

/**
 * Injective sanitizer: [A-Za-z0-9-] pass through; every other character
 * (including '_') becomes `_<hex codepoint>_`, then the result is prefixed
 * 'viz-'. Because '_' only ever starts an escape, decoding is unambiguous, so
 * distinct inputs always give distinct ids ("a:b" and "a_b" no longer collide).
 */
export function sanitizeId(raw: string): string {
  let out = 'viz-'
  for (const ch of String(raw)) {
    out += /[A-Za-z0-9-]/.test(ch) ? ch : `_${ch.codePointAt(0)!.toString(16)}_`
  }
  return out
}

export function svgUrlRef(id: string): string {
  return `url(#${id})`
}
