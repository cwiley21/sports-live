import type { Prediction } from '../../hooks/usePredictionsQuery';
import { useMyPicks } from '../../hooks/useMyPicks';
import { isOpen, pickStatus, statusLabel } from '../../utils/pickStatus';
import { SgpLegList } from '../sgp/SgpLegList';
import { SgpResultBadge } from '../sgp/SgpResultBadge';
import '../../styles/GameDetail.css';

const signed = (n: number) => `${n > 0 ? '+' : ''}${Math.round(n)} pts`;

const sgpChipLabel = (p: Prediction) => {
  const n = p.sgp_legs?.length;
  const base = n ? `SGP ${n} legs` : p.pick;
  if (p.sgp_result) return `${base} · ${p.sgp_result.status}`;
  return p.sgp_legs?.some((l) => l.live_value != null) ? `${base} · Live` : base;
};

export function MyPicksPanel({
  gameId,
  compact = false,
  live = false,
}: {
  gameId: string;
  compact?: boolean;
  live?: boolean;
}) {
  const { data, isLoading } = useMyPicks(gameId, live);
  const picks = data?.predictions ?? [];

  if (compact) {
    if (picks.length === 0) return null;
    return (
      <div className="gd-picks-strip" aria-label="Your picks">
        <span className="gd-picks-strip-label">Your picks</span>
        {picks.map((p) => (
          <span key={p.id} className="gd-pick-chip">
            {p.prediction_type === 'sgp' ? sgpChipLabel(p) : p.pick}
            {p.wager_amount ? ` · ${Math.round(p.wager_amount)}` : ''}
          </span>
        ))}
      </div>
    );
  }

  return (
    <section className="gd-card">
      <h3 className="gd-card-title">My picks</h3>
      {isLoading && <div className="gd-muted">Loading...</div>}
      {!isLoading && picks.length === 0 && <div className="gd-muted">You didn't pick this game</div>}
      <ul className="gd-picks">
        {picks.map((p) => {
          const isSgp = p.prediction_type === 'sgp';
          const ps = pickStatus(p);
          const settled = !isOpen(ps);
          const status = statusLabel(ps);
          let delta: number | null = null;
          if (isSgp && p.sgp_result) {
            delta = typeof p.points_awarded === 'number' ? p.points_awarded : -(p.wager_amount ?? 0);
          } else if (p.is_correct === true) delta = p.points_awarded;
          else if (p.is_correct === false) delta = p.points_awarded < 0 ? p.points_awarded : -(p.wager_amount ?? 0);
          const gameLive = isSgp && !settled && !!p.sgp_legs?.some((l) => l.live_value != null);
          return (
            <li key={p.id} className="gd-pick-row">
              <div className="gd-pick-main">
                <span className="gd-pick-desc">{p.pick}</span>
                <span className="gd-muted">
                  {p.prediction_type}
                  {p.play_type ? ` · ${p.play_type}` : ''}
                  {p.wager_amount ? ` · wager ${Math.round(p.wager_amount)}` : ''}
                </span>
              </div>
              {isSgp && p.sgp_result ? (
                <SgpResultBadge result={p.sgp_result} wager={p.wager_amount} playType={p.play_type} />
              ) : (
                <span className={`gd-pick-status gd-pick-${isOpen(ps) ? 'pending' : ps}`}>{status}</span>
              )}
              <span className="gd-pick-delta">{delta == null ? '' : signed(delta)}</span>
              {isSgp && <SgpLegList legs={p.sgp_legs} gameLive={gameLive} />}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
