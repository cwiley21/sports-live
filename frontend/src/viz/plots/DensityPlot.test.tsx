import { describe, it, expect, afterEach, vi } from 'vitest'
import { render, cleanup, fireEvent } from '@testing-library/react'
import { FieldProjectionContext } from '../surfaces/FootballField'
import { createProjection } from '../core/projection'
import { COURT_BOUNDS } from '../surfaces/courtGeometry'

vi.mock('./density', async (orig) => {
  const actual = await orig<typeof import('./density')>()
  return { ...actual, computeDensity: vi.fn(actual.computeDensity) }
})
import * as density from './density'
import { DensityPlot } from './DensityPlot'

afterEach(() => {
  cleanup()
  vi.mocked(density.computeDensity).mockClear()
})

const proj = createProjection({ bounds: COURT_BOUNDS, width: 52, height: 49, padding: 1, flipY: true })
const wrap = (children: React.ReactNode) => (
  <svg>
    <FieldProjectionContext.Provider value={proj}>{children}</FieldProjectionContext.Provider>
    <circle className="sibling" r={1} />
  </svg>
)
const pts = Array.from({ length: 30 }, (_, i) => ({ x: Math.cos(i) * 3, y: 12 + Math.sin(i * 1.7) * 3 }))

describe('DensityPlot', () => {
  it('renders five evenodd band paths, clipped by a sanitized clipPath id', () => {
    const { container } = render(wrap(<DensityPlot points={pts} />))
    const paths = container.querySelectorAll('path.viz-density-band')
    expect(paths).toHaveLength(5)
    paths.forEach((p, i) => {
      expect(p.getAttribute('fill-rule')).toBe('evenodd')
      expect(p.classList.contains(`viz-density-band--${i + 1}`)).toBe(true)
      expect(p.getAttribute('d')).not.toMatch(/NaN/)
    })
    const clip = container.querySelector('clipPath')!
    expect(clip.id).toMatch(/^viz-[A-Za-z0-9_-]+-density-clip$/)
    expect(container.querySelector('g[clip-path]')?.getAttribute('clip-path')).toBe(`url(#${clip.id})`)
    expect(container.querySelector('.viz-density text')).toBeNull()
  })

  it('computes once across a re-render and pointer events on a sibling', () => {
    const { container, rerender } = render(wrap(<DensityPlot points={pts} />))
    rerender(wrap(<DensityPlot points={pts} />))
    fireEvent.pointerMove(container.querySelector('.sibling')!)
    expect(density.computeDensity).toHaveBeenCalledTimes(1)
  })

  it('empty input renders no band paths and the empty text', () => {
    const { container, getByText } = render(wrap(<DensityPlot points={[]} />))
    expect(container.querySelectorAll('path.viz-density-band')).toHaveLength(0)
    expect(getByText('No shots to plot.')).toBeTruthy()
  })

  it('highlightBand marks exactly one band and does not recompute', () => {
    const { container, rerender } = render(wrap(<DensityPlot points={pts} highlightBand={2} />))
    const active = () => Array.from(container.querySelectorAll('path.viz-density-band')).map((p) => p.classList.contains('viz-density-band--active'))
    expect(active()).toEqual([false, false, true, false, false])
    rerender(wrap(<DensityPlot points={pts} highlightBand={null} />))
    expect(active()).toEqual([false, false, false, false, false])
    rerender(wrap(<DensityPlot points={pts} highlightBand={4} />))
    expect(active()).toEqual([false, false, false, false, true])
    expect(density.computeDensity).toHaveBeenCalledTimes(1)
  })
})
