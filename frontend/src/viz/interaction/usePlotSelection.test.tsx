import { describe, it, expect, vi } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { usePlotSelection } from './usePlotSelection'
import type { PlotSelection } from './usePlotSelection'
import { DENSE_MARK_THRESHOLD, isDense } from './denseRule'

let sel: PlotSelection

function Host({ focusable = true, keys = ['a', 'b'] }: { focusable?: boolean; keys?: string[] }) {
  sel = usePlotSelection()
  return (
    <div>
      <div data-testid="root" {...sel.rootProps}>
        {keys.map((k) => (
          <button key={k} data-testid={k} {...sel.markProps(k, { label: `Mark ${k.toUpperCase()}`, focusable })} />
        ))}
      </div>
      <p data-testid="outside">outside</p>
    </div>
  )
}

describe('usePlotSelection', () => {
  it('adds button semantics only for focusable marks', () => {
    const { rerender } = render(<Host />)
    const a = screen.getByTestId('a')
    expect(a.getAttribute('role')).toBe('button')
    expect(a.getAttribute('tabindex')).toBe('0')
    expect(a.getAttribute('aria-pressed')).toBe('false')
    expect(a.getAttribute('aria-label')).toBe('Mark A')
    rerender(<Host focusable={false} />)
    const a2 = screen.getByTestId('a')
    expect(a2.getAttribute('data-mark-key')).toBe('a')
    expect(a2.hasAttribute('aria-pressed')).toBe(false)
    expect(a2.hasAttribute('aria-label')).toBe(false)
    expect(a2.hasAttribute('tabindex')).toBe(false)
    expect(a2.hasAttribute('role')).toBe(false)
  })

  it('toggles on click and moves the pin', () => {
    render(<Host />)
    fireEvent.click(screen.getByTestId('a'))
    expect(sel.pinnedKey).toBe('a')
    expect(sel.isPinned('a')).toBe(true)
    fireEvent.click(screen.getByTestId('a'))
    expect(sel.pinnedKey).toBeNull()
    fireEvent.click(screen.getByTestId('a'))
    fireEvent.click(screen.getByTestId('b'))
    expect(sel.pinnedKey).toBe('b')
  })

  it('pins with Enter and Space and ignores other keys', () => {
    render(<Host />)
    const a = screen.getByTestId('a')
    expect(fireEvent.keyDown(a, { key: 'Enter' })).toBe(false)
    expect(sel.pinnedKey).toBe('a')
    expect(fireEvent.keyDown(a, { key: ' ' })).toBe(false)
    expect(sel.pinnedKey).toBeNull()
    fireEvent.keyDown(a, { key: 'x' })
    expect(sel.pinnedKey).toBeNull()
  })

  it('clears on Escape at the root and at the document, and drops the listener when unpinned', () => {
    render(<Host />)
    fireEvent.click(screen.getByTestId('a'))
    fireEvent.keyDown(screen.getByTestId('root'), { key: 'Escape' })
    expect(sel.pinnedKey).toBeNull()
    fireEvent.click(screen.getByTestId('b'))
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(sel.pinnedKey).toBeNull()
    const spy = vi.spyOn(document, 'addEventListener')
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(spy).not.toHaveBeenCalled()
    spy.mockRestore()
  })

  it('clears on an outside pointerdown only', () => {
    render(<Host />)
    fireEvent.click(screen.getByTestId('a'))
    fireEvent.pointerDown(screen.getByTestId('b'))
    expect(sel.pinnedKey).toBe('a')
    fireEvent.pointerDown(document.body)
    expect(sel.pinnedKey).toBeNull()
  })

  it('previews on pointer and focus; blur keeps a pin', () => {
    render(<Host />)
    const a = screen.getByTestId('a')
    fireEvent.pointerEnter(a, { pointerType: 'mouse' })
    expect(sel.previewKey).toBe('a')
    fireEvent.pointerLeave(a)
    expect(sel.previewKey).toBeNull()
    fireEvent.pointerEnter(a, { pointerType: 'touch' })
    expect(sel.previewKey).toBeNull()
    // jsdom has no real :focus-visible, so stub it for both outcomes.
    a.matches = () => false
    fireEvent.focus(a)
    expect(sel.previewKey).toBeNull()
    a.matches = () => true
    fireEvent.focus(a)
    expect(sel.previewKey).toBe('a')
    fireEvent.click(a)
    fireEvent.blur(a)
    expect(sel.previewKey).toBeNull()
    expect(sel.pinnedKey).toBe('a')
  })

  it('pinned wins over preview for activeKey', () => {
    render(<Host />)
    fireEvent.pointerEnter(screen.getByTestId('b'), { pointerType: 'mouse' })
    expect(sel.activeKey).toBe('b')
    fireEvent.click(screen.getByTestId('a'))
    expect(sel.activeKey).toBe('a')
    expect(sel.anchor).not.toBeNull()
  })

  it('drops a pin whose mark disappears so hover works again (WR-01)', () => {
    const { rerender } = render(<Host />)
    fireEvent.click(screen.getByTestId('a'))
    expect(sel.pinnedKey).toBe('a')
    rerender(<Host keys={['b']} />)
    expect(sel.pinnedKey).toBeNull()
    fireEvent.pointerEnter(screen.getByTestId('b'), { pointerType: 'mouse' })
    expect(sel.activeKey).toBe('b')
  })

  it('ignores Enter and Space auto-repeat (WR-06)', () => {
    render(<Host />)
    const a = screen.getByTestId('a')
    fireEvent.keyDown(a, { key: 'Enter' })
    expect(sel.pinnedKey).toBe('a')
    fireEvent.keyDown(a, { key: 'Enter', repeat: true })
    fireEvent.keyDown(a, { key: ' ', repeat: true })
    expect(sel.pinnedKey).toBe('a')
  })

  it('re-measures the anchor on window resize (WR-04)', () => {
    render(<Host />)
    const a = screen.getByTestId('a')
    let left = 10
    a.getBoundingClientRect = () => ({ left, top: 0, width: 5, height: 5 }) as DOMRect
    fireEvent.click(a)
    expect(sel.anchor?.markRect.left).toBe(10)
    left = 99
    act(() => {
      window.dispatchEvent(new Event('resize'))
    })
    expect(sel.anchor?.markRect.left).toBe(99)
  })

  it('exports the dense threshold at 50', () => {
    expect(DENSE_MARK_THRESHOLD).toBe(50)
    expect(isDense(50)).toBe(false)
    expect(isDense(51)).toBe(true)
  })
})
