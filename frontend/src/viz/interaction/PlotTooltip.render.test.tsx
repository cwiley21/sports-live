import { describe, it, expect } from 'vitest'
import { render } from '@testing-library/react'
import { PlotTooltip } from './PlotTooltip'
import type { PlotSelection } from './usePlotSelection'

const rect = { left: 0, top: 0, width: 400, height: 300 }
const base = {
  rootProps: {} as PlotSelection['rootProps'],
  rootRef: { current: null },
  previewKey: null,
  markProps: () => ({ 'data-mark-key': 'k' }) as ReturnType<PlotSelection['markProps']>,
  toggle: () => {},
  clear: () => {},
  isPinned: () => false,
}

describe('PlotTooltip', () => {
  it('renders nothing without an active key', () => {
    const sel: PlotSelection = { ...base, pinnedKey: null, activeKey: null, anchor: null }
    const { container } = render(<PlotTooltip selection={sel} title="t" lines={[]} />)
    expect(container.firstChild).toBeNull()
  })

  it('renders markup-like text as text and marks the pinned state', () => {
    const evil = '<img src=x onerror=alert(1)>'
    const sel: PlotSelection = {
      ...base,
      pinnedKey: 'k',
      activeKey: 'k',
      anchor: { markRect: { left: 200, top: 150, width: 10, height: 10 }, figureRect: rect },
    }
    const { container } = render(<PlotTooltip selection={sel} title={evil} lines={['line']} />)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('.viz-tooltip--pinned')).not.toBeNull()
    expect(container.querySelector('.viz-tooltip__title')?.textContent).toBe(evil)
  })
})
