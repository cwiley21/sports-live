import { describe, it, expect, afterEach, vi } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import { AxiosError, AxiosHeaders } from 'axios'
import { Scoreboard } from './Scoreboard'
import type { SportSlate } from '../hooks/useSportOrder'

afterEach(cleanup)

function failed(error: unknown): SportSlate {
  return {
    data: undefined,
    isError: true,
    error,
    isFetching: false,
    refetch: vi.fn(),
    streamHealthy: false,
  } as unknown as SportSlate
}

function httpError(status: number) {
  const config = { headers: new AxiosHeaders() }
  return new AxiosError('fail', 'ERR_BAD_RESPONSE', config, null, {
    status, statusText: '', headers: {}, config, data: {},
  })
}

describe('Scoreboard error state', () => {
  it('names the data provider when the backend says it is unavailable (503)', () => {
    render(<Scoreboard sport="nfl" query={failed(httpError(503))} />)
    expect(screen.getByRole('alert').textContent).toContain('Live NFL scores are unavailable from our data provider right now.')
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy()
  })

  it('keeps the generic message for other failures', () => {
    render(<Scoreboard sport="nfl" query={failed(httpError(500))} />)
    expect(screen.getByRole('alert').textContent).toContain("Couldn't load NFL games.")
  })
})
