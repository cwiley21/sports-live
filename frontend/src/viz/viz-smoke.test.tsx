import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/react'
import { useId } from 'react'

function Hello() {
  return <p>hello viz</p>
}

function IdProbe() {
  const id = useId()
  return <span data-testid="probe">{id}</span>
}

describe('viz test harness', () => {
  it('renders a component into jsdom', () => {
    render(<Hello />)
    expect(document.body.textContent).toContain('hello viz')
  })

  it('useId returns a non-empty string', () => {
    const { getByTestId } = render(<IdProbe />)
    expect(getByTestId('probe').textContent?.length).toBeGreaterThan(0)
  })
})
