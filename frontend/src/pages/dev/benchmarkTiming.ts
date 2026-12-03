// Timing and formatting helpers for the dev-only benchmark (ADV-04).
// Measurements are taken from click handlers, not effects: main.tsx uses StrictMode, which double-invokes
// effects in development and would double every measured step.
import { flushSync } from 'react-dom'

export const SURFACES = ['Points', 'Hex', 'Density'] as const
export type Surface = (typeof SURFACES)[number]
export const SIZES = [100, 1000, 10000] as const
export const METRICS = ['Initial render', 'Update', 'Interaction', 'Paint'] as const
export const MISSING = '—'

export interface BenchmarkRow {
  surface: Surface
  size: number
  initial: number | null
  update: number | null
  interaction: number | null
  paint: number | null
}

export const formatSize = (n: number): string => n.toLocaleString('en-US')

export function median(values: readonly number[]): number {
  const s = [...values].sort((a, b) => a - b)
  const m = s.length >> 1
  return s.length % 2 === 1 ? s[m] : (s[m - 1] + s[m]) / 2
}

/** Runs fn inside flushSync (so the DOM is committed on return) and returns elapsed ms. */
export function timeCommit(fn: () => void): number {
  const t0 = performance.now()
  flushSync(fn)
  return performance.now() - t0
}

/** Commit plus two requestAnimationFrame waits, resolving elapsed ms. Used only for the Paint column. */
export function timePaint(fn: () => void): Promise<number> {
  return new Promise((resolve) => {
    const t0 = performance.now()
    flushSync(fn)
    requestAnimationFrame(() => {
      requestAnimationFrame(() => resolve(performance.now() - t0))
    })
  })
}

export const emptyRows = (): BenchmarkRow[] =>
  SURFACES.flatMap((surface) => SIZES.map((size) => ({ surface, size, initial: null, update: null, interaction: null, paint: null })))

export const formatMs = (v: number | null): string => (v === null ? MISSING : v.toFixed(1))

export function formatResultsMarkdown(rows: readonly BenchmarkRow[], envLine: string): string {
  const head = `| Surface | Events | ${METRICS.join(' | ')} |`
  const sep = `| --- | --- | ${METRICS.map(() => '---').join(' | ')} |`
  const body = rows.map(
    (r) => `| ${r.surface} | ${formatSize(r.size)} | ${[r.initial, r.update, r.interaction, r.paint].map(formatMs).join(' | ')} |`,
  )
  return [envLine, '', head, sep, ...body].join('\n')
}
