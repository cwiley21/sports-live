import { useState } from 'react';
import type { Game } from '../../api/client';
import { oddsAPI } from '../../api/client';
import { SPORTS, type SportId } from '../../config/sports';
import { useGameOdds, useLiveOdds } from '../../hooks/useOddsQuery';
import { liveErrorOf } from '../../hooks/usePredictionsQuery';
import { shouldQueryPregameOdds, isLiveGame, isFinalGame, quoteForPick, liveCellState, formatFetchedAt, liveReasonCopy } from '../../utils/liveOdds';
import { useSlipStore, type SingleMarket } from '../../store/slipStore';
import { formatAmerican } from '../../utils/odds';
import { isGameLocked } from '../../utils/gameState';

interface GameLinesRowProps {
  sport: SportId;
  game: Game;
}

const signed = (n: number) => (n > 0 ? `+${n}` : `${n}`);

export function GameLinesRow({ sport, game }: GameLinesRowProps) {
  const [expanded, setExpanded] = useState(false);
  const oddsQuery = useGameOdds(sport, game.id, shouldQueryPregameOdds(game));
  const liveQuery = useLiveOdds(sport, game.id, expanded && isLiveGame(game));
  const odds = oddsQuery.data;
  const singles = useSlipStore((s) => s.singles);
  const toggleSingle = useSlipStore((s) => s.toggleSingle);
  const applyRefreshQuote = useSlipStore((s) => s.applyRefreshQuote);

  const away = (game.awayTeam?.abbreviation ?? 'AWAY').toUpperCase();
  const home = (game.homeTeam?.abbreviation ?? 'HOME').toUpperCase();
  const gameLabel = `${away} @ ${home}`;
  const locked = isGameLocked(game);
  const live = game.status?.state === 'in';

  const isSelected = (market: SingleMarket, pick: string) =>
    singles.some((x) => x.id === `${sport}:${game.id}:${market}` && x.pick === pick);

  const tap = (market: SingleMarket, pick: string, label: string, line: number | null, oddsAtPick: number | null) => {
    if (locked || oddsAtPick == null) return;
    toggleSingle({ id: `${sport}:${game.id}:${market}`, sport, gameId: game.id, gameLabel, market, pick, label, line, oddsAtPick });
  };

  const spread = odds?.spread ?? null;
  const homeSpreadOdds = odds?.spread_odds ?? null;
  // The away side has its own price; fall back to the shared one only when it is missing
  // (the server applies the same fallback when it prices the pick).
  const awaySpreadOdds = odds?.spread_away_odds ?? homeSpreadOdds;
  // Spread is stored from the home perspective as the old form displayed it: away = -spread, home = spread.
  const awaySpread = spread != null ? -spread : null;
  const homeSpread = spread;

  const cell = (
    key: string,
    market: SingleMarket,
    pick: string,
    top: string,
    sub: string,
    label: string,
    line: number | null,
    price: number | null,
    disabled: boolean,
  ) => {
    const selected = isSelected(market, pick);
    return (
      <button
        key={key}
        type="button"
        className={`lines-cell${selected ? ' selected' : ''}`}
        aria-pressed={selected}
        disabled={disabled || locked}
        onClick={() => tap(market, pick, label, line, price)}
      >
        <span className="lines-cell-top">{top}</span>
        {sub && <span className="lines-cell-sub">{sub}</span>}
      </button>
    );
  };

  const prob = (p?: number | null) => (p != null ? `${(p * 100).toFixed(1)}%` : '');
  const spreadDisabled = spread == null || homeSpreadOdds == null;
  const spreadLabel = SPORTS[sport].spreadLabel;

  const teamRow = (side: 'away' | 'home') => {
    const abbr = side === 'away' ? away : home;
    const ml = side === 'away' ? odds?.away_ml_odds ?? null : odds?.home_ml_odds ?? null;
    const mlProb = side === 'away' ? odds?.away_ml_prob : odds?.home_ml_prob;
    const sp = side === 'away' ? awaySpread : homeSpread;
    const spreadOdds = side === 'away' ? awaySpreadOdds : homeSpreadOdds;
    const total = odds?.total ?? null;
    const isAway = side === 'away';
    const totalOdds = isAway ? odds?.over_odds ?? null : odds?.under_odds ?? null;
    const totalPick = isAway ? 'OVER' : 'UNDER';
    return (
      <div className="lines-team-row" key={side}>
        <span className="lines-team">{abbr}</span>
        {cell(
          'ml',
          'moneyline',
          abbr,
          ml != null ? formatAmerican(ml) : '-',
          prob(mlProb),
          `${abbr} ML (${formatAmerican(ml)})`,
          null,
          ml,
          ml == null,
        )}
        {cell(
          'sp',
          'spread',
          abbr,
          sp != null ? signed(sp) : '-',
          spreadOdds != null ? formatAmerican(spreadOdds) : '',
          `${abbr} ${sp != null ? signed(sp) : ''} (${formatAmerican(spreadOdds)})`,
          sp,
          spreadOdds,
          spreadDisabled,
        )}
        {cell(
          'tot',
          'over_under',
          totalPick,
          total != null ? `${isAway ? 'O' : 'U'} ${total}` : '-',
          totalOdds != null ? formatAmerican(totalOdds) : '',
          `${isAway ? 'Over' : 'Under'} ${total ?? ''}`,
          total,
          totalOdds,
          total == null || totalOdds == null,
        )}
      </div>
    );
  };

  // Defensive: useBoardGames currently filters out post games.
  if (isFinalGame(game)) return <div className="lines-row"><span className="lines-game">{gameLabel}</span> <span className="badge info lines-badge">Final</span></div>;

  if (isLiveGame(game)) {
    const data = liveQuery.data;
    const rateLimited = liveErrorOf(liveQuery.error).code === 'live_rate_limited';
    const usable = data?.status === 'available' && (!liveQuery.isError || rateLimited);
    const offMarkets = data?.markets_off ?? [];
    const marketNames: Record<SingleMarket, string> = { moneyline: 'Moneyline', spread: 'Spread', over_under: 'Total' };
    const message = liveQuery.isFetching ? 'Checking live odds...'
      : rateLimited ? liveReasonCopy('live_rate_limited')
      : liveQuery.isError || data?.status === 'failed' ? liveReasonCopy('live_unavailable')
      : data?.status === 'closed' ? 'Live betting is closed for this game right now.'
      : data?.status === 'not_offered' ? 'Live betting is not available for this game right now.' : '';
    const refresh = async () => {
      const result = await liveQuery.refetch();
      if (result.isError || !result.data) return;
      for (const item of useSlipStore.getState().singles) {
        if (item.placement === 'live' && item.sport === sport && item.gameId === game.id) {
          applyRefreshQuote(item.id, quoteForPick(result.data, item.market, item.pick, item.gameLabel));
        }
      }
    };
    const liveTeamRow = (side: 'away' | 'home') => {
      const abbr = side === 'away' ? away : home;
      return <div className="lines-team-row" key={side}>
        <span className="lines-team">{abbr}</span>
        {(['moneyline', 'spread', 'over_under'] as const).map(market => {
          const pick = market === 'over_under' ? side === 'away' ? 'OVER' : 'UNDER' : abbr;
          const state = liveCellState(data, market, market === 'over_under' ? pick : side);
          const q = data ? quoteForPick(data, market, pick, gameLabel) : null;
          const top = state === 'off' ? 'OFF' : !usable || !q || q.oddsAtPick == null ? '-'
            : market === 'moneyline' ? formatAmerican(q.oddsAtPick)
            : market === 'spread' ? signed(q.line!) : `${pick === 'OVER' ? 'O' : 'U'} ${q.line}`;
          const priceText = usable && state === 'open' && q?.oddsAtPick != null && market !== 'moneyline' ? formatAmerican(q.oddsAtPick) : '';
          const label = market === 'moneyline' ? `${abbr} ML (${formatAmerican(q?.oddsAtPick)})`
            : market === 'spread' ? `${abbr} ${q?.line != null ? signed(q.line) : ''} (${formatAmerican(q?.oddsAtPick)})`
            : `${pick === 'OVER' ? 'Over' : 'Under'} ${q?.line ?? ''}`;
          return <button key={market} type="button"
            className={`lines-cell lines-cell--live${state === 'off' ? ' is-off' : ''}${liveQuery.isPending && liveQuery.isFetching ? ' is-skeleton' : ''}${isSelected(market, pick) ? ' selected' : ''}`}
            disabled={!usable || state !== 'open' || liveQuery.isFetching || q?.oddsAtPick == null}
            aria-label={state === 'off' ? `${marketNames[market]} off for ${pick}` : `${label}, live ${marketNames[market].toLowerCase()}`}
            aria-pressed={isSelected(market, pick)}
            onClick={() => { if (q?.oddsAtPick != null) toggleSingle({ id: `${sport}:${game.id}:${market}`, sport, gameId: game.id, gameLabel,
              market, pick, label, ...q, placement: 'live' }); }}>
            <span className="lines-cell-top">{top}</span>
            {priceText && <span className="lines-cell-sub">{priceText}</span>}
          </button>;
        })}
      </div>;
    };
    return <div className="lines-row lines-row--live" aria-busy={expanded && liveQuery.isFetching || undefined}>
      <div className="lines-live-head">
        <span className="badge live"><span className="live-dot" />Live</span>
        <span>{away} {game.awayTeam?.score ?? '-'}-{game.homeTeam?.score ?? '-'} {home} · {game.status?.detail}</span>
        <button type="button" className="lines-live-toggle" aria-expanded={expanded} onClick={() => setExpanded(x => !x)}>
          {expanded ? 'Hide live odds' : 'Show live odds'}
        </button>
      </div>
      {expanded && <>
        <div className="lines-cols" aria-hidden="true"><span>ML</span><span>{spreadLabel}</span><span>Total</span></div>
        {liveTeamRow('away')}{liveTeamRow('home')}
        {data && <div className="lines-live-meta">{[data.provider, data.fetched_at ? `fetched ${formatFetchedAt(data.fetched_at)}` : null].filter(Boolean).join(' · ')}</div>}
        <div className={`lines-status${liveQuery.isError ? ' lines-status--error' : ''}`} aria-live="polite">{message}</div>
        {usable && offMarkets.map(market => <div className="lines-status lines-status--warn" aria-live="polite" key={market}>
          {marketNames[market as SingleMarket] ?? 'Market'} is off for now. Other markets may still be open.
        </div>)}
        <button type="button" className="submit-btn" disabled={liveQuery.isFetching} onClick={refresh}>{liveQuery.isFetching ? 'Refreshing...' : 'Refresh live odds'}</button>
      </>}
    </div>;
  }

  return (
    <div className={`lines-row${locked ? ' is-locked' : ''}`} aria-disabled={locked || undefined}>
      <div className="lines-row-head">
        <span className="lines-game">
          {gameLabel}
        {locked && (
            <span className="badge info lines-badge">
              {live && <span className="live-dot" />}
              {live ? 'Live' : 'Started'}
            </span>
          )}
        </span>
        <span className="lines-cols" aria-hidden="true">
          <span>ML</span>
          <span>{spreadLabel}</span>
          <span>Total</span>
        </span>
      </div>
      {teamRow('away')}
      {teamRow('home')}
      {oddsQuery.isError && (
        <div className="lines-error">
          <span>Odds not available yet.</span>
          <button
            type="button"
            className="submit-btn"
            disabled={locked}
            onClick={async () => {
              await oddsAPI.refreshOdds(sport, game.id);
              oddsQuery.refetch();
            }}
          >
            Refresh Odds
          </button>
        </div>
      )}
    </div>
  );
}
