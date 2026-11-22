import { useMemo, useState, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useBankroll } from '../../hooks/useBankrollQuery';
import { useBoardGames } from '../../hooks/useBoardGames';
import { placeSlip, submitGameParlay, type SlipItemResult } from '../../hooks/usePredictionsQuery';
import { effectiveMode, resolvePlayType, useSlipStore, itemMovedView } from '../../store/slipStore';
import { isGameLocked } from '../../utils/gameState';
import { slipPreflight } from '../../utils/slipPreflight';
import { formatReturns } from '../../utils/payout';
import { eligibleLineSingles, parlayBlockReason, type MovedLeg } from '../../utils/parlay';
import { SlipSingles } from './SlipSingles';
import { SlipParlay } from './SlipParlay';
import { SlipLineParlay } from './SlipLineParlay';
import '../../styles/Slip.css';

interface Confirmed {
  id: string;
  label: string;
  text: string;
}

/** `emptyFallback` renders instead of nothing when the slip is empty (desktop rail shows Open picks). */
export function Slip({ emptyFallback = null }: { emptyFallback?: ReactNode }) {
  const singles = useSlipStore((s) => s.singles);
  const parlay = useSlipStore((s) => s.parlay);
  const stake = useSlipStore((s) => s.stake);
  const mode = useSlipStore((s) => s.mode);
  const lineStake = useSlipStore((s) => s.lineStake);
  const notice = useSlipStore((s) => s.notice);
  const { clearAll } = useSlipStore.getState();
  const queryClient = useQueryClient();
  const { data: bankroll } = useBankroll();
  const { gameById } = useBoardGames();

  const [pending, setPending] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [ambiguous, setAmbiguous] = useState(false);
  const [confirmed, setConfirmed] = useState<Confirmed[]>([]);
  const [moved, setMoved] = useState<MovedLeg[]>([]);
  const [parlayCode, setParlayCode] = useState<string | null>(null);

  const lockedGameIds = useMemo(() => {
    const out = new Set<string>();
    gameById.forEach((entry, id) => {
      if (isGameLocked(entry.game)) out.add(id);
    });
    return out;
  }, [gameById]);

  const legs = parlay?.legs ?? [];
  const n = legs.length;
  const itemCount = singles.length + (n > 0 ? 1 : 0);
  const parlayMode = effectiveMode({ mode, singles }, lockedGameIds) === 'parlay';
  const canToggle = eligibleLineSingles(singles, lockedGameIds).length >= 2;

  if (itemCount === 0 && confirmed.length === 0) return <>{emptyFallback}</>;

  if (itemCount === 0) {
    return (
      <aside className="slip" aria-label="Slip">
        <ConfirmedList items={confirmed} />
        <button type="button" className="slip__clear" onClick={() => setConfirmed([])}>
          Dismiss
        </button>
      </aside>
    );
  }

  const balance = bankroll?.current_balance;
  const { effective } = parlay ? resolvePlayType(parlay.playType, n) : { effective: 'power' as const };
  const pre = slipPreflight({
    singles,
    parlayLegs: legs,
    parlayGameId: parlay?.gameId,
    parlayStake: stake,
    balance,
    lockedGameIds,
    mode: parlayMode ? 'parlay' : 'singles',
    lineStake,
    singlesBlockReason: parlayMode ? parlayBlockReason(singles, lockedGameIds) : null,
  });
  // A moved single that left the slip must not keep Place blocked with no Accept control.
  const movedById = new Map(moved.filter((m) => singles.some((s) => s.id === `${m.sport}:${m.game_id}:${m.market}`))
    .map(m => [`${m.sport}:${m.game_id}:${m.market}`, m]));
  singles.forEach(item => { const m = itemMovedView(item); if (m) movedById.set(item.id, m); });
  const activeMoved = [...movedById.values()];
  const movedBlock = activeMoved.length > 0;
  const placeOk = pre.ok && !movedBlock;
  const totalStake = parlayMode
    ? (lineStake ?? 0)
    : singles.reduce((sum, s) => sum + (s.stake ?? 0), 0) + (n > 0 ? (stake ?? 0) : 0);
  const reason = pending ? 'Submitting...' : movedBlock ? 'Accept the new odds to continue' : pre.reason;

  const chooseMode = (m: 'singles' | 'parlay') => {
    const st = useSlipStore.getState();
    if (m === 'parlay' && st.lineStake == null) {
      const first = st.singles.find((x) => x.stake != null && x.stake > 0);
      if (first) st.setLineStake(first.stake);
    }
    st.setMode(m);
    setMoved([]);
    setErrors({});
    setAmbiguous(false);
  };

  const acceptMoved = () => {
    useSlipStore.getState().applyMovedLegs(activeMoved);
    setMoved([]);
    setErrors({});
  };
  const clearItemError = (id: string) => setErrors(prev => {
    const next = { ...prev };
    delete next[id];
    return next;
  });
  const hasLive = singles.some(s => s.placement === 'live');

  const placeParlay = async () => {
    if (lineStake == null) return;
    setPending(true);
    setErrors({});
    setAmbiguous(false);
    setParlayCode(null);
    try {
      const r = await submitGameParlay(queryClient, singles, lineStake);
      if (r.ok) {
        const text = formatReturns(lineStake + lineStake * (r.payoutMultiplier ?? 0), lineStake);
        setConfirmed((prev) => [...prev, { id: 'game-parlay', label: 'Parlay', text }]);
      } else if (r.moved && r.moved.length > 0) {
        setMoved(r.moved);
        setErrors({ 'game-parlay': 'Odds changed. Review the new prices.' });
      } else {
        setErrors({ 'game-parlay': r.error });
        setParlayCode(r.code ?? null);
        if (r.ambiguous) setAmbiguous(true);
      }
    } finally {
      setPending(false);
    }
  };

  const place = async () => {
    if (!placeOk || pending) return;
    if (parlayMode) {
      await placeParlay();
      return;
    }
    setPending(true);
    setErrors({});
    setAmbiguous(false);
    const labels = new Map(singles.map((s) => [s.id, s.label]));
    let results: SlipItemResult[] = [];
    try {
      results = await placeSlip(queryClient, singles, parlay, stake, effective);
    } finally {
      setPending(false);
    }
    const errs: Record<string, string> = {};
    const done: Confirmed[] = [];
    // Moved singles were not placed: show old -> new and wait for Accept (never auto-apply).
    setMoved(results.flatMap((r) => r.moved ?? []));
    for (const r of results) {
      if (r.moved && r.moved.length > 0) continue;
      if (r.ok) {
        const label = r.id === 'parlay' ? 'Parlay' : (labels.get(r.id) ?? r.id);
        const text =
          r.payoutMultiplier != null && r.stake != null
            ? formatReturns(r.stake + r.stake * r.payoutMultiplier, r.stake)
            : 'placed';
        done.push({ id: r.id, label, text });
      } else {
        errs[r.id] = r.error ?? 'Unable to place';
        if (r.ambiguous) setAmbiguous(true);
      }
    }
    setErrors(errs);
    if (done.length) setConfirmed((prev) => [...prev, ...done]);
  };

  return (
    <aside className="slip" aria-label="Slip">
      <div className="slip__header slip__header--top">
        <strong>Slip</strong>
        <button
          type="button"
          className="slip__clear"
          onClick={() => {
            clearAll();
            setErrors({});
          }}
        >
          Clear all
        </button>
      </div>

      <ConfirmedList items={confirmed} />

      {notice && <p className="slip-notice" aria-live="polite">{notice}</p>}

      {canToggle && (
        <div className="subtab-selector slip__mode" role="group" aria-label="Slip mode">
          <button
            type="button"
            className={`sport-btn${!parlayMode ? ' active' : ''}`}
            aria-pressed={!parlayMode}
            disabled={pending}
            onClick={() => chooseMode('singles')}
          >
            Singles
          </button>
          <button
            type="button"
            className={`sport-btn${parlayMode ? ' active' : ''}`}
            aria-pressed={parlayMode}
            disabled={pending}
            onClick={() => chooseMode('parlay')}
          >
            Parlay
          </button>
        </div>
      )}

      {parlayMode ? (
        <SlipLineParlay
          balance={balance}
          lockedGameIds={lockedGameIds}
          moved={activeMoved}
          onAcceptMoved={acceptMoved}
          error={errors['game-parlay']}
          canRefresh={parlayCode != null && ['live_stale', 'live_unavailable', 'live_off'].includes(parlayCode)}
          onRefreshed={() => {
            clearItemError('game-parlay');
            setParlayCode(null);
          }}
          disabled={pending}
        />
      ) : (
        <SlipSingles
          balance={balance}
          lockedGameIds={lockedGameIds}
          errors={errors}
          moved={activeMoved}
          onAcceptMoved={acceptMoved}
          onRefreshed={clearItemError}
          disabled={pending}
        />
      )}
      <SlipParlay
        balance={balance}
        locked={!!parlay && lockedGameIds.has(parlay.gameId)}
        error={errors.parlay}
        disabled={pending}
      />

      {ambiguous && (
        <div className="error-inline" role="alert">
          Check My picks before retrying
        </div>
      )}

      <div className="slip__place">
        <p className="slip__total">Total stake: {totalStake} pts</p>
        <button
          type="button"
          className="submit-btn-bottom"
          disabled={!placeOk || pending}
          aria-describedby="slip-reason"
          onClick={place}
        >
          {pending
            ? 'Placing...'
            : parlayMode
              ? 'Place parlay'
              : hasLive && singles.length === 1 && n === 0 ? 'Place live pick' : `Place ${itemCount} ${itemCount === 1 ? 'pick' : 'picks'}`}
        </button>
        {hasLive && <p className="slip-notice">Live bets are graded on the final score.</p>}
        {parlayMode && n > 0 && <p className="slip-notice">Place the parlay or the prop slip first</p>}
        <p className="slip-reason" id="slip-reason">
          {reason ?? ''}
        </p>
      </div>
    </aside>
  );
}

function ConfirmedList({ items }: { items: Confirmed[] }) {
  if (items.length === 0) return null;
  return (
    <ul className="slip__confirmed" role="status">
      {items.map((c) => (
        <li key={c.id}>
          Placed: {c.label} - {c.text}
        </li>
      ))}
    </ul>
  );
}

export default Slip;
