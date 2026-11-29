import { describe, it, expect } from 'vitest'
import { labelFontSize, renderedPx, MIN_LABEL_PX, MIN_LABEL_WIDTH_PX } from './text'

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
