import { useState } from 'react';
import { useSlipStore } from '../../store/slipStore';
import { StakeInput } from './StakeInput';
import { formatAmerican } from '../../utils/odds';
import { formatPts, formatReturns } from '../../utils/payout';
import { fetchLiveOdds } from '../../hooks/useOddsQuery';
import { liveErrorOf } from '../../hooks/usePredictionsQuery';
import { liveReasonCopy, quoteForPick } from '../../utils/liveOdds';
import { MAX_PARLAY_LEGS, parlayEligibility, parlayPricing, withRemoveHint, type MovedLeg } from '../../utils/parlay';

interface Props {
  balance?: number;
  lockedGameIds: Set<string>;
  moved: MovedLeg[];
  onAcceptMoved: () => void;
  error?: string;
  /** show the manual Refresh live odds button (last refusal was a live_* code) */
  canRefresh?: boolean;
  onRefreshed?: () => void;
  disabled?: boolean;
}

export function SlipLineParlay({ balance, lockedGameIds, moved, onAcceptMoved, error, canRefresh, onRefreshed, disabled }: Props) {
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState('');
  const singles = useSlipStore((s) => s.singles);
  const lineStake = useSlipStore((s) => s.lineStake);
  const { setLineStake, removeSingle } = useSlipStore.getState();
  if (singles.length === 0) return null;

  // One fetch per distinct live game per tap. Results become pending quotes; never overwrite displayed values.
  const refresh = async () => {
    setRefreshing(true);
    setRefreshError('');
    const live = useSlipStore.getState().singles.filter((x) => x.placement === 'live');
    const games = new Map<string, typeof live>();
    for (const it of live) {
      const key = `${it.sport}:${it.gameId}`;
      games.set(key, [...(games.get(key) ?? []), it]);
    }
    let allOk = true;
    try {
      for (const group of games.values()) {
        try {
          const data = await fetchLiveOdds(group[0].sport, group[0].gameId);
          for (const it of group) {
            useSlipStore.getState().applyRefreshQuote(it.id, quoteForPick(data, it.market, it.pick, it.gameLabel));
          }
        } catch (err) {
          allOk = false;
          setRefreshError(liveReasonCopy(liveErrorOf(err).code));
        }
      }
    } finally {
      setRefreshing(false);
    }
    if (allOk) onRefreshed?.();
  };

  const elig = parlayEligibility(singles, lockedGameIds);
  const pricing = parlayPricing(singles, lineStake);
  const movedById = new Map(moved.map((m) => [`${m.sport}:${m.game_id}:${m.market}`, m]));
  const atCap = singles.length >= MAX_PARLAY_LEGS;

  return (
    <section className="slip__section" aria-label="Parlay">
      <div className="slip__header">
        <strong>Parlay</strong>
        <span className="slip__count">
          {singles.length} legs{atCap ? ` (max ${MAX_PARLAY_LEGS})` : ''}
        </span>
      </div>
      <ul className="slip__singles">
        {singles.map((s) => {
          const reason = elig.get(s.id) ?? null;
          const m = movedById.get(s.id);
          const cls = ['slip__single', 'slip__leg--parlay'];
          if (s.placement !== 'live' && lockedGameIds.has(s.gameId)) cls.push('is-locked');
          if (reason) cls.push('is-ineligible');
          if (m) cls.push('is-moved');
          return (
            <li key={s.id} className={cls.join(' ')}>
              <div className="slip__single-head">
                <div>
                  <div className="slip__single-game">{s.gameLabel}</div>
                  {s.placement === 'live' && (
                    <span className="slip__live-tag"><span className="live-dot" />Live</span>
                  )}
                  <div className="slip__single-label">
                    {s.label}
                    {s.oddsAtPick != null && <span className="slip__leg-price"> {formatAmerican(s.oddsAtPick)}</span>}
                  </div>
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
              {reason && <p className="slip-notice">{withRemoveHint(reason)}</p>}
              {m && (
                <p className="slip-notice">
                  Odds changed: {formatAmerican(m.old_odds)} → {formatAmerican(m.new_odds)}
                  {m.old_line !== m.new_line && m.new_line != null
                    ? ` (line ${m.old_line ?? '-'} → ${m.new_line})`
                    : ''}
                </p>
              )}
            </li>
          );
        })}
      </ul>
      {moved.length > 0 && (
        <button type="button" className="slip__accept" onClick={onAcceptMoved} disabled={disabled}>
          Accept new odds
        </button>
      )}
      <StakeInput value={lineStake} onChange={setLineStake} max={balance} disabled={disabled} />
      <p className="slip__returns">
        {pricing.decimal != null && pricing.american != null
          ? `${formatAmerican(pricing.american)}${
              lineStake != null && lineStake > 0 && pricing.returns != null
                ? ` · Stake ${formatPts(lineStake)} → ${formatReturns(pricing.returns, lineStake)}`
                : ''
            }`
          : 'Odds unavailable'}
      </p>
      {error && <div className="error-inline">{error}</div>}
      {refreshError && <div className="error-inline" aria-live="polite">{refreshError}</div>}
      {canRefresh && (
        <button type="button" className="submit-btn" disabled={disabled || refreshing} onClick={refresh}>
          {refreshing ? 'Refreshing...' : 'Refresh live odds'}
        </button>
      )}
    </section>
  );
}
