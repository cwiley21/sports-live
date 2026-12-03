// Shared scales (ADV-03): sequential, diverging-around-a-baseline and categorical, plus legends.
// Pure and dependency-free. Thresholds are explicit parameters, never inferred from data.
// The diverging scale serves the dev playground and later phases; no production NBA view uses
// hue for sign (the Hex view is size-only).

export type ScaleKind = 'unshaded' | 'step' | 'level' | 'missing' | 'category'

export interface ScaleStyle {
  kind: ScaleKind
  /** Token name without the --viz- prefix, e.g. 'density-3'. null means no fill. */
  cssVar: string | null
  /** 0 = unshaded / missing / level; 1.. = ordered steps. */
  step: number
  /** Non-color sign marker (diverging only). */
  glyph: '▲' | '▼' | '—' | null
  /** The input value, never clamped. null for missing. */
  value: number | null
  label?: string
}

export interface ScaleLegendEntry {
  cssVar: string | null
  glyph: string | null
  text: string
}

/** Sentinel for null, undefined and NaN. Never equal to any step of any scale. */
export const MISSING: ScaleStyle = Object.freeze({
  kind: 'missing',
  cssVar: null,
  step: -1,
  glyph: '—',
  value: null,
}) as ScaleStyle

const MISSING_LEGEND: ScaleLegendEntry = { cssVar: null, glyph: '—', text: 'Missing (—): no value' }

const isMissingValue = (v: number | null | undefined): v is null | undefined =>
  v === null || v === undefined || typeof v !== 'number' || Number.isNaN(v)

/**
 * Stability flag: true when the sample is smaller than minSample.
 * This is a flag for rates that may move a lot with one more event, not a significance test.
 */
export function isUnstableRate(n: number, minSample: number): boolean {
  return n < minSample
}

// ---------------------------------------------------------------- sequential

export interface SequentialScale {
  domain: readonly [number, number]
  thresholds: readonly number[]
  style(v: number | null | undefined): ScaleStyle
  legend(): ScaleLegendEntry[]
}

/** Fractions of max where steps 1..5 begin. Documented default; callers may pass their own. */
export const DEFAULT_SEQUENTIAL_FRACTIONS = [0.1, 0.25, 0.4, 0.6, 0.8] as const

/** Threshold text without float noise: 0.3 * 1 renders as "0.3", not "0.30000000000000004". */
const formatThreshold = (t: number): string => String(Number(t.toPrecision(10)))

/**
 * Five-step sequential scale over the fixed domain [0, max]. A value below the first threshold
 * is step 0 ("not shaded"), which is distinct from MISSING.
 */
export function createSequentialScale(opts: {
  max: number
  thresholds?: readonly number[]
  cssVarPrefix?: string
  unit?: string
}): SequentialScale {
  // An empty, zero or NaN maximum (no data, or all-zero data) would give five equal thresholds of 0 and throw.
  // Fall back to the unit domain: nothing is shaded and the legend still renders (WR-05).
  const max = Number.isFinite(opts.max) && opts.max > 0 ? opts.max : 1
  const prefix = opts.cssVarPrefix ?? 'density'
  const unit = opts.unit ?? ''
  const thresholds = opts.thresholds ?? DEFAULT_SEQUENTIAL_FRACTIONS.map((f) => f * max)
  if (thresholds.length !== 5) throw new Error('sequential scale needs exactly 5 thresholds')
  for (let i = 1; i < thresholds.length; i += 1) {
    if (!(thresholds[i] > thresholds[i - 1])) throw new Error('thresholds must be strictly increasing')
  }
  return {
    domain: [0, max],
    thresholds,
    style(v) {
      if (isMissingValue(v)) return MISSING
      let step = 0
      for (let i = 0; i < thresholds.length; i += 1) if (v >= thresholds[i]) step = i + 1
      return {
        kind: step === 0 ? 'unshaded' : 'step',
        cssVar: step === 0 ? null : `${prefix}-${step}`,
        step,
        glyph: null,
        value: v,
      }
    },
    legend() {
      const out: ScaleLegendEntry[] = [{ cssVar: null, glyph: null, text: `Below ${formatThreshold(thresholds[0])}${unit}: not shaded` }]
      thresholds.forEach((t, i) => {
        out.push({ cssVar: `${prefix}-${i + 1}`, glyph: null, text: `${formatThreshold(t)}${unit} or more` })
      })
      out.push(MISSING_LEGEND)
      return out
    },
  }
}

// ---------------------------------------------------------------- diverging

export interface DivergingScale {
  baseline: number
  domain: readonly [number, number]
  style(v: number | null | undefined): ScaleStyle
  legend(): ScaleLegendEntry[]
}

/** Steps per side; magnitude bands are equal thirds of the half-domain. */
const DIVERGING_STEPS = 3

/**
 * Diverging scale around a baseline (default 0) with a fixed domain (default +-10 points).
 * Sign is always carried by a glyph, never by hue alone. Values beyond the domain take the end
 * step; the carried value is not clamped. A value that rounds to 0.0 is level and has no glyph.
 */
export function createDivergingScale(opts: { baseline?: number; halfDomain?: number } = {}): DivergingScale {
  const baseline = opts.baseline ?? 0
  const half = opts.halfDomain ?? 10
  return {
    baseline,
    domain: [baseline - half, baseline + half],
    style(v) {
      if (isMissingValue(v)) return MISSING
      const d = v - baseline
      if (Math.abs(Math.round(d * 10) / 10) === 0) {
        return { kind: 'level', cssVar: null, step: 0, glyph: null, value: v }
      }
      const frac = Math.min(1, Math.abs(d) / half)
      const step = Math.max(1, Math.min(DIVERGING_STEPS, Math.ceil(frac * DIVERGING_STEPS)))
      const up = d > 0
      return {
        kind: 'step',
        cssVar: up ? 'zone-above' : 'zone-below',
        step,
        glyph: up ? '▲' : '▼',
        value: v,
      }
    },
    legend() {
      return [
        { cssVar: 'zone-below', glyph: '▼', text: `${half} pts or more below` },
        { cssVar: null, glyph: null, text: 'Level with league' },
        { cssVar: 'zone-above', glyph: '▲', text: `${half} pts or more above` },
        MISSING_LEGEND,
      ]
    },
  }
}

// ---------------------------------------------------------------- categorical

export interface CategoricalEntry {
  id: string
  cssVar: string
  label: string
}

export interface CategoricalScale {
  entries: readonly CategoricalEntry[]
  style(id: string | null | undefined): ScaleStyle
  legend(): ScaleLegendEntry[]
}

const DEFAULT_CATEGORIES: readonly CategoricalEntry[] = [
  { id: 'hex', cssVar: 'hex', label: 'Hex (shot volume)' },
  { id: 'above', cssVar: 'zone-above-edge', label: 'Above league' },
  { id: 'below', cssVar: 'zone-below-edge', label: 'Below league' },
]

/** Three categories by default (hex, above-edge, below-edge tokens), each with a text label. */
export function createCategoricalScale(entries: readonly CategoricalEntry[] = DEFAULT_CATEGORIES): CategoricalScale {
  return {
    entries,
    style(id) {
      if (id === null || id === undefined) return MISSING
      const i = entries.findIndex((e) => e.id === id)
      if (i < 0) return MISSING
      return { kind: 'category', cssVar: entries[i].cssVar, step: i + 1, glyph: null, value: null, label: entries[i].label }
    },
    legend() {
      return [...entries.map((e) => ({ cssVar: e.cssVar, glyph: null, text: e.label })), MISSING_LEGEND]
    },
  }
}
