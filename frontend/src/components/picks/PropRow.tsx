import type { PlayerProp } from '../../api/client';
import type { SportId } from '../../config/sports';
import { useSlipStore } from '../../store/slipStore';
import { PlayerLink } from '../PlayerLink';
import { formatPropStat } from '../../utils/propLabels';

interface PropRowProps {
  sport: SportId;
  prop: PlayerProp;
  disabled?: boolean;
  showPlayer?: boolean;
  onTap: (prop: PlayerProp, pick: 'more' | 'less') => void;
}

export function PropRow({ sport, prop, disabled = false, showPlayer = true, onTap }: PropRowProps) {
  const parlay = useSlipStore((s) => s.parlay);
  const legCount = parlay?.legs.length ?? 0;
  const bound = !!parlay && parlay.sport === sport && parlay.gameId === String(prop.game_id);
  const selectedLeg = bound
    ? parlay!.legs.find((l) => l.playerName === prop.player_name && l.statType === prop.stat_type)
    : undefined;
  const pickType = selectedLeg?.pick;
  const capped = legCount >= 6 && !selectedLeg;
  const inert = disabled || capped;

  const press = (pick: 'more' | 'less') => {
    if (disabled) return;
    onTap(prop, pick);
  };

  return (
    <div className={`pick-row${disabled ? ' is-locked' : ''}`} data-selected={!!selectedLeg} data-pick={pickType}>
      <div className="pick-row-player">
        {showPlayer && <PlayerLink sport={sport} id={prop.player_espn_id} name={prop.player_name} />}
      </div>
      <span className="pick-row-stat">{formatPropStat(prop.stat_type)}</span>
      <span className="pick-row-line">{prop.line}</span>
      <div className="pick-buttons">
        <button
          type="button"
          className={`pick-btn less ${pickType === 'less' ? 'selected' : ''}${capped ? ' is-capped' : ''}`}
          aria-disabled={inert || undefined}
          onClick={() => press('less')}
        >
          Less
        </button>
        <button
          type="button"
          className={`pick-btn more ${pickType === 'more' ? 'selected' : ''}${capped ? ' is-capped' : ''}`}
          aria-disabled={inert || undefined}
          onClick={() => press('more')}
        >
          More
        </button>
      </div>
    </div>
  );
}
