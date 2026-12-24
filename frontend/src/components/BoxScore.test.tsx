import { describe, it, expect, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BoxScore } from './BoxScore'
import type { BoxScoreResponse } from '../hooks/useBoxScoreQuery'

afterEach(cleanup)

const empty = {
  awayTeam: { team: 'Away', categories: [] },
  homeTeam: { team: 'Home', categories: [] },
} as unknown as BoxScoreResponse

const populated = {
  awayTeam: {
    team: 'Away',
    categories: [
      { name: 'passing', title: 'Passing', labels: ['YDS'], athletes: [{ name: 'QB One', stats: { YDS: '250' } }], totals: {} },
    ],
  },
  homeTeam: { team: 'Home', categories: [] },
} as unknown as BoxScoreResponse

describe('BoxScore empty state', () => {
  it('shows NFL copy for nfl', () => {
    const { container } = render(<BoxScore data={empty} isLoading={false} isError={false} sport="nfl" />)
    expect(container.querySelector('.boxscore-empty')?.textContent).toBe('Box score not yet available')
  })
  it.each(['nba', 'mlb'] as const)('keeps old copy for %s', (sport) => {
    render(<BoxScore data={empty} isLoading={false} isError={false} sport={sport} />)
    expect(screen.getByText('Box score available once the game starts.')).toBeTruthy()
  })
  it('keeps loading and error text', () => {
    render(<BoxScore isLoading isError={false} />)
    expect(screen.getByText('Loading box score...')).toBeTruthy()
    cleanup()
    render(<BoxScore isLoading={false} isError />)
    expect(screen.getByText('Could not load box score.')).toBeTruthy()
  })
  it('renders populated layout', () => {
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <BoxScore data={populated} isLoading={false} isError={false} sport="nfl" />
      </QueryClientProvider>,
    )
    expect(container.querySelector('.boxscore-empty')).toBeNull()
    expect(screen.getByText('QB One')).toBeTruthy()
  })
})
