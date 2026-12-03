// Pure one-line summary formatters for plots (UI-SPEC "Visible one-line summary pattern").
// Values arrive preformatted as strings; this module never imports from components/.
// Wording is descriptive only.

export type RateSummary = {
  subject: string
  metric: string
  value: string | null | undefined
  n: number
  thing: string
  season: string
  league?: string | null
}

export type CountSummary = {
  subject: string
  metric: string
  value: string | null | undefined
  n: number
  thing: string
  season: string
}

const hasValue = (v: string | null | undefined): v is string => typeof v === 'string' && v.trim() !== ''

export function missingLine(metric: string): string {
  return `${metric}: No data`
}

export function summarizeRate(s: RateSummary): string {
  if (!hasValue(s.value)) return missingLine(`${s.subject} ${s.metric}`)
  const base = `${s.subject} ${s.metric} ${s.value} on ${s.n} ${s.thing} in ${s.season}`
  return hasValue(s.league) ? `${base}; league ${s.league}.` : `${base}.`
}

export function summarizeCount(s: CountSummary): string {
  if (!hasValue(s.value)) return missingLine(`${s.subject} ${s.metric}`)
  return `${s.subject} ${s.metric} ${s.value} on ${s.n} ${s.thing} in ${s.season}.`
}

// Difference in percentage points, one decimal, explicit sign. Never uses a percent sign.
export function summarizeDelta(pp: number | null | undefined): string {
  if (typeof pp !== 'number' || !Number.isFinite(pp)) return 'No data'
  const rounded = Math.round(Math.abs(pp) * 10) / 10
  const sign = pp < 0 && rounded !== 0 ? '-' : '+'
  return `${sign}${rounded.toFixed(1)} pp`
}

export function illustrativeSummary(lead: string): string {
  return `${lead} Illustrative: typical alignment, not tracked.`
}

export function smallSampleLine(n: number, thing: string): string {
  return `Small sample: ${n} ${thing}.`
}
