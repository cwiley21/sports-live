import { describe, it, expect, vi, afterEach } from 'vitest'
import { median, timeCommit, timePaint, emptyRows, formatResultsMarkdown } from './benchmarkTiming'

afterEach(() => vi.unstubAllGlobals())

describe('median', () => {
  it('handles odd, even and single arrays without mutating input', () => {
    const a = [5, 1, 3]
    expect(median(a)).toBe(3)
    expect(a).toEqual([5, 1, 3])
    expect(median([4, 1, 3, 2])).toBe(2.5)
    expect(median([7])).toBe(7)
  })
})

describe('timeCommit', () => {
  it('runs fn and returns a finite non-negative ms value', () => {
    const fn = vi.fn()
    const ms = timeCommit(fn)
    expect(fn).toHaveBeenCalledOnce()
    expect(Number.isFinite(ms)).toBe(true)
    expect(ms).toBeGreaterThanOrEqual(0)
  })
})

describe('timePaint', () => {
  it('waits for two animation frames', async () => {
    const cbs: FrameRequestCallback[] = []
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => { cbs.push(cb); return cbs.length })
    const fn = vi.fn()
    const p = timePaint(fn)
    expect(fn).toHaveBeenCalledOnce()
    expect(cbs).toHaveLength(1)
    cbs[0](0)
    expect(cbs).toHaveLength(2)
    cbs[1](0)
    const ms = await p
    expect(Number.isFinite(ms)).toBe(true)
    expect(ms).toBeGreaterThanOrEqual(0)
  })
})

describe('formatResultsMarkdown', () => {
  it('has the environment line first, 9 data rows and 4 metric columns', () => {
    const rows = emptyRows()
    rows[0].initial = 1.234
    const md = formatResultsMarkdown(rows, 'Browser: x')
    const lines = md.split('\n')
    expect(lines[0]).toBe('Browser: x')
    const table = lines.filter((l) => l.startsWith('|'))
    expect(table).toHaveLength(2 + 9)
    expect(table[0]).toBe('| Surface | Events | Initial render | Update | Interaction | Paint |')
    expect(table[2]).toBe('| Points | 100 | 1.2 | — | — | — |')
    expect(table[10]).toBe('| Density | 10,000 | — | — | — | — |')
  })
})
