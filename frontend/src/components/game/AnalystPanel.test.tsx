import { describe, it, expect, afterEach, beforeEach, vi } from 'vitest';
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useAppStore } from '../../store/appStore';

const mockGetCached = vi.fn();
const mockAnalyzeGame = vi.fn();
const mockAnalyzeProps = vi.fn();
const mockAsk = vi.fn();

vi.mock('../../api/analyst', () => ({
  analystAPI: {
    getCached: (...a: unknown[]) => mockGetCached(...a),
    analyzeGame: (...a: unknown[]) => mockAnalyzeGame(...a),
    analyzeProps: (...a: unknown[]) => mockAnalyzeProps(...a),
    ask: (...a: unknown[]) => mockAsk(...a),
  },
}));

import { AnalystPanel } from './AnalystPanel';

function renderPanel() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AnalystPanel sport="nfl" gameId="401999111" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  mockGetCached.mockReset();
  mockAnalyzeGame.mockReset();
  mockAnalyzeProps.mockReset();
  mockAsk.mockReset();
  useAppStore.setState({
    isAuthenticated: true,
    authStatus: 'authenticated',
    user: { user_id: 1, username: 'tester', email: 't@example.com' },
  });
});

afterEach(cleanup);

describe('AnalystPanel', () => {
  it('displays cached game card and switches to top prop picks tab', async () => {
    mockGetCached.mockResolvedValue({
      sport: 'nfl',
      game_id: '401999111',
      available: true,
      context_hash: 'abc',
      data_status: { missing_fields: ['injuries'] },
      game: {
        sport: 'nfl',
        game_id: '401999111',
        lean_side: 'KC',
        spread_view: 'KC -2.5 backed by rest edge.',
        total_view: '48.5 leans under in 15 mph wind.',
        confidence: 'medium',
        key_edges: ['KC +1d rest'],
        risk_flags: ['Wind 15 mph'],
        summary: 'Slight lean KC -2.5.',
        data_status: { missing_fields: ['injuries'] },
        provider: 'gemini',
        cached: true,
        context_hash: 'abc',
      },
      props: {
        sport: 'nfl',
        game_id: '401999111',
        picks: [
          {
            prop_id: 10,
            player_name: 'Patrick Mahomes',
            team: 'KC',
            stat_type: 'player_pass_yds',
            line: 265.5,
            direction: 'OVER',
            confidence: 'high',
            rationale: '4 of last 5 over 265.5.',
          },
        ],
        summary: 'Mahomes passing yards over stands out.',
        data_status: { missing_fields: [] },
        provider: 'gemini',
        cached: true,
        context_hash: 'def',
      },
    });

    renderPanel();

    expect(await screen.findByText('Lean: KC')).toBeTruthy();
    expect(screen.getByText('Slight lean KC -2.5.')).toBeTruthy();
    expect(screen.getByText('injuries')).toBeTruthy();

    fireEvent.click(screen.getByRole('tab', { name: 'Top Prop Picks' }));
    expect(await screen.findByText('Patrick Mahomes')).toBeTruthy();
    expect(screen.getByText('OVER')).toBeTruthy();
  });

  it('submits a quick prompt chip via analystAPI.ask', async () => {
    mockGetCached.mockResolvedValue({
      sport: 'nfl',
      game_id: '401999111',
      available: false,
      game: null,
      props: null,
      data_status: { missing_fields: [] },
      context_hash: 'abc',
    });
    mockAsk.mockResolvedValue({
      sport: 'nfl',
      game_id: '401999111',
      question: 'Best prop value?',
      answer: 'Mahomes Over 265.5 pass yds (4/5 L5).',
      cited_prop_ids: [10],
      cited_metrics: ['L5 4/5'],
      confidence: 'high',
      data_status: { missing_fields: [] },
      provider: 'gemini',
      cached: false,
      context_hash: 'abc',
    });

    renderPanel();

    const chip = await screen.findByRole('button', { name: 'Best prop value?' });
    fireEvent.click(chip);

    await waitFor(() => {
      expect(mockAsk).toHaveBeenCalledWith('nfl', '401999111', 'Best prop value?');
    });
    expect(await screen.findByText('Mahomes Over 265.5 pass yds (4/5 L5).')).toBeTruthy();
  });
});
