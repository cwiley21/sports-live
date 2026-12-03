import { describe, it, expect } from 'vitest'
import { labelFontSize, renderedPx, MIN_LABEL_PX, MIN_LABEL_WIDTH_PX, unitsForPx, estimateTextWidthUnits, REFERENCE_RENDER_WIDTH_PX, DEFAULT_RENDER_WIDTH_PX } from './text'

describe('text sizing', () => {
  it('renders >= 11px at 360px wide for typical and extreme viewBox widths', () => {
    for (const w of [100, 553.33, 1200]) {
      expect(renderedPx(labelFontSize(w), w, MIN_LABEL_WIDTH_PX)).toBeGreaterThanOrEqual(MIN_LABEL_PX - 0.01)
    }
  })
  it('is larger in viewBox units for a wider viewBox', () => {
    expect(labelFontSize(1000)).toBeGreaterThan(labelFontSize(500))
  })
})

describe('shared label helpers', () => {
  it('unitsForPx converts CSS px to viewBox units', () => {
    expect(unitsForPx(11, 52, 312)).toBeCloseTo((11 * 52) / 312, 12)
    expect(unitsForPx(11, 52, 0)).toBeCloseTo((11 * 52) / DEFAULT_RENDER_WIDTH_PX, 12)
  })
  it('estimateTextWidthUnits uses text length', () => {
    expect(estimateTextWidthUnits('Restricted', 11, 6)).toBeCloseTo((10 * 0.62 * 11) / 6, 12)
    expect(REFERENCE_RENDER_WIDTH_PX).toBe(312)
  })
})
