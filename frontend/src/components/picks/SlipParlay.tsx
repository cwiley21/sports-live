import { usePayoutTables, tierPreviewFor } from '../../hooks/usePredictionsQuery';
import { resolvePlayType, useSlipStore, SLIP_MAX_LEGS } from '../../store/slipStore';
import { TierPreview } from '../sgp/TierPreview';
import { StakeInput } from './StakeInput';
import { PlayTypeToggle } from './PlayTypeToggle';
import { formatPropStat } from '../../utils/propLabels';

interface Props {
  balance?: number;
  locked: boolean;
  error?: string;
  disabled?: boolean;
}

export function SlipParlay({ balance, locked, error, disabled }: Props) {
  const parlay = useSlipStore((s) => s.parlay);
  const stake = useSlipStore((s) => s.stake);
  const { setStake, setPlayType, removeLeg, clearParlay } = useSlipStore.getState();
  const { data: payoutTables } = usePayoutTables();

  if (!parlay || parlay.legs.length === 0) return null;
  const legs = parlay.legs;
  const n = legs.length;
  const { effective, notice } = resolvePlayType(parlay.playType, n);

  return (
    <section className={`slip__section${locked ? ' is-locked' : ''}`} aria-label="Parlay">
      <div className="slip__header">
        <strong>Parlay · {parlay.gameLabel}</strong>
        <span className="slip__count">
          {n}/{SLIP_MAX_LEGS} picks
        </span>
        <button type="button" className="slip__clear" onClick={clearParlay}>
          Clear
        </button>
      </div>
      {locked && <p className="slip-notice">A game has started: remove it</p>}

      <ul className="slip__legs">
        {legs.map((l) => (
          <li key={l.propId} className="slip__leg">
            <span className="slip__leg-text">
              {l.playerName} {formatPropStat(l.statType)} {l.pick === 'more' ? 'More' : 'Less'} {l.line}
            </span>
            <button
              type="button"
              className="slip__leg-remove"
              aria-label={`Remove ${l.playerName} leg`}
              onClick={() => removeLeg(l.propId)}
            >
              ×
            </button>
          </li>
        ))}
      </ul>

      <div className="slip__row">
        <PlayTypeToggle effective={effective} legCount={n} onChange={setPlayType} />
        {notice && (
          <p className="slip-notice" role="status">
            {notice}
          </p>
        )}
      </div>

      <StakeInput value={stake} onChange={setStake} max={balance} disabled={disabled} />

      {n >= 2 && stake != null && stake > 0 && (
        <TierPreview
          variant="slip"
          tiers={tierPreviewFor(payoutTables, effective, n, stake)}
          wager={stake}
          legCount={n}
        />
      )}
      {error && <div className="error-inline">{error}</div>}
    </section>
  );
}
