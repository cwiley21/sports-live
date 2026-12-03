import { describe, it, expect } from 'vitest'
import {
  illustrativeSummary,
  missingLine,
  smallSampleLine,
  summarizeCount,
  summarizeDelta,
  summarizeRate,
} from './plotSummary'

const rate = {
  subject: 'Team defense',
  metric: '4-rusher completion',
  value: '64.8%',
  n: 210,
  thing: 'attempts',
  season: '2025',
  league: '61.0%',
}

describe('plotSummary', () => {
  it('formats a rate with league', () => {
    expect(summarizeRate(rate)).toBe('Team defense 4-rusher completion 64.8% on 210 attempts in 2025; league 61.0%.')
  })

  it('drops the league clause when absent', () => {
    expect(summarizeRate({ ...rate, league: undefined })).toBe('Team defense 4-rusher completion 64.8% on 210 attempts in 2025.')
  })

  it('reports No data for a missing value', () => {
    for (const value of [null, undefined, '']) {
      const out = summarizeRate({ ...rate, value })
      expect(out).toContain('No data')
      expect(out).not.toMatch(/\b0\b/)
    }
    expect(missingLine('EPA')).toBe('EPA: No data')
  })

  it('marks illustrative text', () => {
    expect(illustrativeSummary('Typical alignment for Cover 3')).toMatch(/Illustrative: typical alignment, not tracked\.$/)
  })

  it('formats deltas in pp without a percent sign', () => {
    expect(summarizeDelta(-23.46)).toBe('-23.5 pp')
    expect(summarizeDelta(4)).toBe('+4.0 pp')
    expect(summarizeDelta(-23.5)).not.toContain('%')
  })

  it('has no causal wording', () => {
    const outs = [
      summarizeRate(rate),
      summarizeRate({ ...rate, value: null }),
      summarizeCount({ subject: 'Team', metric: 'sacks', value: '12', n: 400, thing: 'dropbacks', season: '2025' }),
      summarizeDelta(-3),
      illustrativeSummary('Typical alignment for Cover 2'),
      smallSampleLine(30, 'dropbacks'),
      missingLine('EPA'),
    ]
    for (const o of outs) expect(o).not.toMatch(/because|caused|led to|drove/i)
  })

  it('formats the small-sample line', () => {
    expect(smallSampleLine(30, 'dropbacks')).toBe('Small sample: 30 dropbacks.')
  })
})
