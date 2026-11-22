import type { ParlayLeg } from '../../hooks/usePredictionsQuery';
import { formatAmerican } from '../../utils/odds';

interface ParlayLegListProps {
  legs?: ParlayLeg[] | null;
  compact?: boolean;
}

const signed = (n: number) => (n > 0 ? `+${n}` : `${n}`);

const VOID_REASONS: Record<string, string> = {
  push: 'push',
  postponed: 'postponed',
  cancelled: 'cancelled',
  canceled: 'cancelled',
  no_result: 'no result',
};

const HINTS: Record<string, string> = {
  covering: 'Covering',
  not_covering: 'Not covering',
  push: 'On the number',
};

function legText(leg: ParlayLeg): string {
  if (leg.market === 'moneyline') return `${leg.pick} ML`;
  if (leg.market === 'spread') return `${leg.pick} ${leg.display_line != null ? signed(leg.display_line) : ''}`.trim();
  const side = /^under/i.test(leg.pick) ? 'Under' : /^over/i.test(leg.pick) ? 'Over' : leg.pick;
  return `${side} ${leg.display_line ?? leg.line ?? ''}`.trim();
}

function legStatus(leg: ParlayLeg): { key: string; label: string } {
  switch (leg.leg_status) {
    case 'won':
      return { key: 'won', label: 'Won' };
    case 'lost':
      return { key: 'lost', label: 'Lost' };
    case 'push':
      return { key: 'push', label: 'Pushed' };
    case 'void':
      return { key: 'void', label: 'Void' };
    default:
      return leg.game_state === 'in' ? { key: 'live', label: 'Live' } : { key: 'pending', label: 'Upcoming' };
  }
}

export function ParlayLegList({ legs, compact = false }: ParlayLegListProps) {
  if (!legs || legs.length === 0) return null;
  if (compact) {
    const won = legs.filter((l) => l.leg_status === 'won').length;
    return <span className="parlay-leg__live">{`${won} of ${legs.length} legs won`}</span>;
  }
  return (
    <ol className="parlay-legs">
      {legs.map((leg) => {
        const st = legStatus(leg);
        const live = st.key === 'live';
        const reason = leg.void_reason ? (VOID_REASONS[leg.void_reason] ?? leg.void_reason) : undefined;
        const hint = live && leg.cover_hint ? HINTS[leg.cover_hint] : null;
        return (
          <li key={leg.id} className="parlay-leg">
            <span className="parlay-leg__game">{leg.game_name}</span>
            <div className="parlay-leg__row">
              <span className="parlay-leg__pick">
                {legText(leg)}
                <span className="parlay-leg__odds">{formatAmerican(leg.odds_at_pick)}</span>
                {leg.placed_live === true && <span className="parlay-leg__placed-live">Placed live</span>}
              </span>
              <span className={`parlay-leg__status parlay-leg__status--${st.key}`} title={reason}>
                {live && <span className="live-dot" />}
                {st.label}
              </span>
            </div>
            {live && (
              <span className="parlay-leg__live">
                {leg.away_abbr} {leg.away_score ?? 0}-{leg.home_score ?? 0} {leg.home_abbr}
                {leg.status_detail ? ` · ${leg.status_detail}` : ''}
                {hint && (
                  <>
                    {' · '}
                    <span className={`parlay-leg__hint--${leg.cover_hint}`}>{hint}</span>
                  </>
                )}
              </span>
            )}
          </li>
        );
      })}
    </ol>
  );
}

export default ParlayLegList;
