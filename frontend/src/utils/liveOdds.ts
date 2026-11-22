import type { Game, LiveOdds } from '../api/client';
import type { SingleMarket } from '../store/slipStore';

// The server alone decides freshness. These helpers fail closed; isGameLocked retains its fail-open rule.
type GameState = Pick<Game, 'status'>;
export function isLiveGame(game: GameState): boolean { return game.status?.state === 'in'; }
export function isFinalGame(game: GameState): boolean { return game.status?.state === 'post'; }
export function shouldQueryPregameOdds(game: GameState): boolean {
  return !isLiveGame(game) && !isFinalGame(game);
}

export function liveCellState(quote: LiveOdds | null | undefined, market: SingleMarket, side: string): 'open' | 'off' | 'none' {
  if (!quote || quote.status !== 'available') return 'none';
  if (quote.markets_off.includes(market)) return 'off';
  const home = side.toLowerCase() === 'home';
  const price = market === 'moneyline' ? (home ? quote.home_ml_odds : quote.away_ml_odds)
    : market === 'spread' ? (home ? quote.spread_home_odds : quote.spread_away_odds)
    : side.toUpperCase() === 'OVER' ? quote.over_odds : quote.under_odds;
  const line = market === 'spread' ? quote.spread : market === 'over_under' ? quote.total : 0;
  return price == null || !Number.isFinite(price) || price === 0 || line == null || !Number.isFinite(line) ? 'none' : 'open';
}
export function isLiveBettable(game: GameState, quote: LiveOdds | null | undefined): boolean {
  return isLiveGame(game) && !!quote && quote.status === 'available' &&
    (['moneyline', 'spread', 'over_under'] as const).some(m =>
      (m === 'over_under' ? ['OVER', 'UNDER'] : ['home', 'away']).some(side => liveCellState(quote, m, side) === 'open'));
}
export function formatFetchedAt(iso: string | null | undefined): string {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}
export function liveReasonCopy(code: string | null | undefined): string {
  const copy: Record<string, string> = {
    live_unavailable: 'Live odds unavailable right now. Refresh to try again.',
    live_stale: 'This live line is out of date. Refresh the odds to get the current line, then place again.',
    live_off: 'Betting is off for this market right now.',
    pregame_closed: 'Pregame line closed: remove it, then add the live line.',
    game_final: 'This game has ended.',
    live_rate_limited: 'Too many refreshes. Try again in a moment.',
    not_live: 'Live odds unavailable right now. Refresh to try again.',
  };
  return copy[code ?? ''] ?? copy.live_unavailable;
}
export function sidesFromLabel(gameLabel: string): { away: string | null; home: string | null } {
  const parts = /^\s*([^@]+?)\s*@\s*([^@]+?)\s*$/.exec(gameLabel);
  return parts ? { away: parts[1].toUpperCase(), home: parts[2].toUpperCase() } : { away: null, home: null };
}
export interface PickQuote {
  line: number | null;
  oddsAtPick: number | null;
  oddsProvider: string | null;
  fetchedAt: string | null;
}
export function quoteForPick(quote: LiveOdds, market: SingleMarket, pick: string, gameLabel: string): PickQuote {
  const { away, home } = sidesFromLabel(gameLabel);
  const selected = pick.toUpperCase();
  const validSide = market === 'over_under' ? ['OVER', 'UNDER'].includes(selected) : selected === home || selected === away;
  const side = market === 'over_under' ? selected : selected === home ? 'home' : 'away';
  const line = market === 'spread' ? quote.spread == null ? null : selected === home ? quote.spread : -quote.spread
    : market === 'over_under' ? quote.total ?? null : null;
  const price = market === 'moneyline' ? selected === home ? quote.home_ml_odds : quote.away_ml_odds
    : market === 'spread' ? selected === home ? quote.spread_home_odds : quote.spread_away_odds
    : selected === 'OVER' ? quote.over_odds : quote.under_odds;
  return { line, oddsAtPick: validSide && liveCellState(quote, market, side) === 'open' ? price ?? null : null,
    oddsProvider: quote.provider, fetchedAt: quote.fetched_at };
}
