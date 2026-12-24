import { describe, it, expect } from 'vitest';
import src from './client.ts?raw';

const text = src as string;

describe('client.ts removed ESPN route functions (SUB-06)', () => {
  it.each([
    'getGamelog',
    'getNbaGamelog',
    'getPlayers',
    'getNews',
    'PlayerGameLogEntry',
    'PlayerGameLogResponse',
    'PlayerRosterEntry',
    'GamePlayersResponse',
    '/players/${playerId}/gamelog',
    '/games/${gameId}/players',
    '/games/${gameId}/news',
    '/nba/players/${playerId}/gamelog',
    '/nba/games/${gameId}/players',
    '/nba/games/${gameId}/news',
  ])('does not contain %s', (needle) => {
    expect(text.includes(needle)).toBe(false);
  });

  it('keeps shared calls', () => {
    expect(text).toContain('gameLog');
    expect(text).toContain('newsAPI');
  });
});
