import { useState } from 'react';
import type { Game } from '../../api/client';
import type { Prediction } from '../../hooks/usePredictionsQuery';
import { SPORTS, type SportId } from '../../config/sports';
import { formatPts, formatReturns } from '../../utils/payout';
import {
  isParlayPick,
  isPlacedLive,
  isSgpPick,
  legProgress,
  parlayBusted,
  pickLabel,
  pickNet,
  pickStatus,
  statusLabel,
} from '../../utils/pickStatus';
import { ParlayLegList } from './ParlayLegList';
import { SgpLegList } from '../sgp/SgpLegList';
import { SgpResultBadge } from '../sgp/SgpResultBadge';
import { TierPreview } from '../sgp/TierPreview';

const signed = (n: number) => `${n > 0 ? '+' : n < 0 ? '-' : ''}${formatPts(Math.abs(n))}`;

export function PickCard({ prediction: p, game }: { prediction: Prediction; game?: Game | null }) {
  const [open, setOpen] = useState(false);
  const sgp = isSgpPick(p);
  const status = pickStatus(p, game);
  const stake = p.wager_amount ?? null;
  const prog = sgp ? legProgress(p) : null;
  const parlay = isParlayPick(p);
  const sport = parlay ? 'Parlay' : (SPORTS[(p.sport ?? 'nfl') as SportId]?.label ?? p.sport);

  let returns: string | null = null;
  if (status === 'won' || status === 'lost') {
    returns = `${signed(pickNet(p, status))} pts`;
  } else if (status === 'refund' || status === 'void') {
    returns = 'stake back';
  } else if (!sgp && !parlay && stake != null && p.payout_multiplier != null) {
    returns = formatReturns(stake + stake * p.payout_multiplier, stake);
  } else if (sgp && stake != null && p.sgp_tiers?.length) {
    const best = p.sgp_tiers.reduce((a, b) => (b.hits > a.hits ? b : a));
    returns = `to win ${formatPts(best.profit)}`;
  }

  if (parlay && returns == null && stake != null && p.payout_multiplier != null) {
    returns = formatReturns(stake + stake * p.payout_multiplier, stake);
  }

  const showScore = !parlay && status === 'live' && game;
  const busted = parlay && parlayBusted(p) && (status === 'open' || status === 'live');

  return (
    <div className={`pick-card pick-card--${status}`}>
      <div className="pick-card__row">
        <div className="pick-card__main">
          <span className="pick-card__game">
            <span className="badge info">{sport}</span> {p.game_name}
            {isPlacedLive(p) && <span className="badge placed-live">Placed live</span>}
          </span>
          <span className="pick-card__label">{pickLabel(p)}</span>
        </div>
        <div className="pick-card__side">
          <span className={`pick-card__status pick-card__status--${status}`}>
            {status === 'live' && <span className="live-dot" />}
            {statusLabel(status)}
          </span>
          {stake != null && <span className="pick-card__stake">{formatPts(stake)} pts</span>}
          {returns && <span className="pick-card__returns">{returns}</span>}
          {busted && <span className="pick-card__busted">Leg lost</span>}
        </div>
      </div>

      {showScore && (
        <p className="pick-card__live">
          {game.awayTeam?.abbreviation} {game.awayTeam?.score} - {game.homeTeam?.score} {game.homeTeam?.abbreviation}
          {prog ? ` · ${prog.hits} of ${prog.total} legs hit` : ''}
        </p>
      )}

      {sgp && (
        <>
          {!open && <SgpLegList legs={p.sgp_legs} compact />}
          <button type="button" className="chip-remove" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
            {open ? 'Hide legs' : 'Show legs'}
          </button>
          {open && (
            <>
              <SgpLegList legs={p.sgp_legs} gameLive={status === 'live'} />
              {p.sgp_result ? (
                <SgpResultBadge result={p.sgp_result} wager={p.wager_amount} playType={p.play_type} />
              ) : (
                <TierPreview tiers={p.sgp_tiers} wager={p.wager_amount} legCount={p.sgp_legs?.length ?? 0} />
              )}
            </>
          )}
        </>
      )}
      {parlay && (
        <>
          {!open && <ParlayLegList legs={p.parlay_legs} compact />}
          <button type="button" className="chip-remove" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
            {open ? 'Hide legs' : 'Show legs'}
          </button>
          {open && <ParlayLegList legs={p.parlay_legs} />}
        </>
      )}
      <p className="created-at">{new Date(p.created_at).toLocaleDateString()}</p>
    </div>
  );
}

export default PickCard;
