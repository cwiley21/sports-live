import type { SgpLeg } from '../../hooks/usePredictionsQuery';
import { formatPropStat } from '../../utils/propLabels';
import '../../styles/Sgp.css';

interface SgpLegListProps {
  legs?: SgpLeg[] | null;
  gameLive?: boolean;
  /** One-line strip of leg marks instead of the full list. */
  compact?: boolean;
}

const VOID_REASONS: Record<string, string> = {
  push: 'push',
  dnp: 'did not play',
  no_stat: 'no stat',
  legacy_line_missing: 'line unavailable',
};

const shortName = (name: string | null): string => {
  if (!name) return 'Unknown';
  const parts = name.trim().split(/\s+/);
  if (parts.length < 2) return name;
  return `${parts[0][0]}. ${parts.slice(1).join(' ')}`;
};

const COMPACT_MARK: Record<string, { mark: string; label: string }> = {
  hit: { mark: '✓', label: 'hit' },
  miss: { mark: '✗', label: 'missed' },
  void: { mark: '–', label: 'void' },
};

export function SgpLegList({ legs, gameLive = false, compact = false }: SgpLegListProps) {
  if (!legs || legs.length === 0) return null;
  if (compact) {
    return (
      <span className="sgp-strip" role="list" aria-label="Leg results">
        {legs.map((leg) => {
          const m =
            COMPACT_MARK[leg.leg_status] ??
            (leg.live_value != null
              ? { mark: '◐', label: 'in progress' }
              : { mark: '–', label: 'pending' });
          return (
            <span
              key={leg.id}
              role="listitem"
              className={`sgp-strip__mark sgp-strip__mark--${leg.leg_status}`}
              title={`${shortName(leg.player_name)}: ${m.label}`}
            >
              {m.mark}
            </span>
          );
        })}
      </span>
    );
  }
  return (
    <ol className="sgp-legs">
      {legs.map((leg) => {
        const status = leg.leg_status;
        let result: string | null = null;
        if (status === 'hit' || status === 'miss') {
          const mark = status === 'hit' ? '✓' : '✗';
          result = `→ ${leg.actual_value ?? '-'} ${mark}`;
        } else if (status === 'void') {
          const reason = leg.void_reason ? (VOID_REASONS[leg.void_reason] ?? leg.void_reason) : null;
          result = reason ? `Void (${reason})` : 'Void';
        } else if (gameLive && leg.live_value != null) {
          result = `${leg.live_value} / ${leg.line ?? '-'}`;
        }
        return (
          <li key={leg.id} className={`sgp-leg sgp-leg--${status}`}>
            <span className="sgp-leg__name">{shortName(leg.player_name)}</span>
            {leg.stat_type && <span className="sgp-leg__stat">{formatPropStat(leg.stat_type)}</span>}
            <span className="sgp-leg__pick">
              {leg.pick === 'more' ? 'More' : 'Less'} {leg.line ?? ''}
            </span>
            {result && <span className="sgp-leg__result">{result}</span>}
          </li>
        );
      })}
    </ol>
  );
}

export default SgpLegList;
