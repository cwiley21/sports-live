import { useState } from 'react';
import { useSlipStore, type SingleItem } from '../../store/slipStore';
import { fetchLiveOdds } from '../../hooks/useOddsQuery';
import { liveErrorOf } from '../../hooks/usePredictionsQuery';
import { liveReasonCopy, formatFetchedAt, quoteForPick } from '../../utils/liveOdds';
import { StakeInput } from './StakeInput';
import { americanToWin, formatAmerican } from '../../utils/odds';
import type { MovedLeg } from '../../utils/parlay';
import { formatReturns } from '../../utils/payout';

interface Props {
  balance?: number;
  lockedGameIds: Set<string>;
  errors: Record<string, string>;
  /** singles the server refused with 409 odds_moved (not placed) */
  moved?: MovedLeg[];
  onAcceptMoved?: () => void;
  onRefreshed?: (id: string) => void;
  disabled?: boolean;
}

export function SlipSingles({ balance, lockedGameIds, errors, moved = [], onAcceptMoved, onRefreshed, disabled }: Props) {
  const [refreshing, setRefreshing] = useState<Record<string, boolean>>({});
  const [refreshErrors, setRefreshErrors] = useState<Record<string, string>>({});
  const singles = useSlipStore((s) => s.singles);
  const { setSingleStake, removeSingle } = useSlipStore.getState();
  if (singles.length === 0) return null;
  const movedById = new Map(moved.map((m) => [`${m.sport}:${m.game_id}:${m.market}`, m]));
  const refresh = async (item: SingleItem) => {
    setRefreshing(prev => ({ ...prev, [item.id]: true }));
    setRefreshErrors(prev => ({ ...prev, [item.id]: '' }));
    try {
      const data = await fetchLiveOdds(item.sport, item.gameId);
      useSlipStore.getState().applyRefreshQuote(item.id, quoteForPick(data, item.market, item.pick, item.gameLabel));
      if (data.status !== 'available') useSlipStore.getState().setRefused(item.id, 'live_unavailable');
      onRefreshed?.(item.id);
    } catch (err) {
      setRefreshErrors(prev => ({ ...prev, [item.id]: liveReasonCopy(liveErrorOf(err).code) }));
    } finally {
      setRefreshing(prev => ({ ...prev, [item.id]: false }));
    }
  };

  return (
    <section className="slip__section" aria-label="Singles">
      <div className="slip__header">
        <strong>Singles</strong>
        <span className="slip__count">{singles.length}</span>
      </div>
      <ul className="slip__singles">
        {singles.map((s) => {
          const locked = s.placement !== 'live' && lockedGameIds.has(s.gameId);
          const stake = s.stake;
          const m = movedById.get(s.id);
          const returns =
            s.oddsAtPick == null
              ? 'Odds unavailable'
              : stake != null && stake > 0
                ? formatReturns(stake + americanToWin(s.oddsAtPick, stake), stake)
                : null;
          return (
            <li key={s.id} className={`slip__single${locked ? ' is-locked' : ''}${m ? ' is-moved' : ''}`}>
              <div className="slip__single-head">
                <div>
                  <div className="slip__single-game">{s.gameLabel}</div>
                  {s.placement === 'live' && <>
                    <span className="slip__live-tag"><span className="live-dot" />Live</span>
                    <div className="slip__live-meta">{[s.oddsProvider, s.fetchedAt ? `fetched ${formatFetchedAt(s.fetchedAt)}` : null].filter(Boolean).join(' · ')}</div>
                  </>}
                  <div className="slip__single-label">{s.label}</div>
                </div>
                <button
                  type="button"
                  className="slip__leg-remove"
                  aria-label={`Remove ${s.label}`}
                  onClick={() => removeSingle(s.id)}
                >
                  ×
                </button>
              </div>
              <StakeInput
                value={stake}
                onChange={(n) => setSingleStake(s.id, n)}
                max={balance}
                disabled={disabled || locked}
              />
              {returns && <p className="slip__returns">{returns}</p>}
              {locked && <p className="slip-notice">Pregame line closed: remove it, then add the live line.</p>}
              {m && (
                <p className="slip-notice">
                  Odds changed: {formatAmerican(m.old_odds)} → {formatAmerican(m.new_odds)}
                  {m.old_line !== m.new_line && m.new_line != null
                    ? ` (line ${m.old_line ?? '-'} → ${m.new_line})`
                    : ''}
                </p>
              )}
              {(refreshErrors[s.id] || s.refused || errors[s.id]) && <div className="error-inline" aria-live="polite">
                {refreshErrors[s.id] || (s.refused ? liveReasonCopy(s.refused) : errors[s.id])}
              </div>}
              {s.placement === 'live' && <button type="button" className="submit-btn" disabled={disabled || refreshing[s.id]} onClick={() => refresh(s)}>
                {refreshing[s.id] ? 'Refreshing...' : 'Refresh live odds'}
              </button>}
            </li>
          );
        })}
      </ul>
      {moved.length > 0 && onAcceptMoved && (
        <button type="button" className="slip__accept" onClick={onAcceptMoved} disabled={disabled}>
          Accept new odds
        </button>
      )}
    </section>
  );
}
