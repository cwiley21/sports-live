import { useQuery } from '@tanstack/react-query';
import type { PlayerProp } from '../../api/client';
import { gameInsightsAPI } from '../../api/gameInsights';
import type { SportId } from '../../config/sports';
import { useSlipStore } from '../../store/slipStore';
import { PlayerLink } from '../PlayerLink';
import { formatPropStat } from '../../utils/propLabels';
import '../../styles/Swiss.css';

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

  const insightsQ = useQuery({
    queryKey: ['props-insights', sport],
    queryFn: () => gameInsightsAPI.propsInsights(sport),
    staleTime: 60_000,
  });
  const key = `${prop.game_id}|${prop.player_name}|${prop.stat_type}`;
  const insight = insightsQ.data?.insights[key];
  const l5Hits = insight?.l5_hits;
  const l5Sum = l5Hits ? l5Hits.reduce((a, b) => a + b, 0) : 0;

  const press = (pick: 'more' | 'less') => {
    if (disabled) return;
    onTap(prop, pick);
  };

  return (
    <div className={`pick-row${disabled ? ' is-locked' : ''}`} data-selected={!!selectedLeg} data-pick={pickType}>
      <div className="pick-row-player">
        {showPlayer && <PlayerLink sport={sport} id={prop.player_espn_id} name={prop.player_name} />}
        {insight && (insight.line_delta || l5Hits?.length || insight.season_games) ? (
          <div className="sw-prop-meta">
            {insight.line_delta != null && insight.line_delta !== 0 && (
              <span className="sw-tag warn">
                {insight.open_line} → {insight.curr_line} {insight.line_delta > 0 ? '↑' : '↓'}
              </span>
            )}
            {l5Hits && l5Hits.length > 0 && (
              <span>
                L{l5Hits.length} <strong className="sw-strong">{l5Sum}/{l5Hits.length}</strong>
                <span className="sw-hit-bars">
                  {l5Hits.map((h, i) => (
                    <span key={i} className={`sw-hit-dot ${h ? 'hit' : 'miss'}`} />
                  ))}
                </span>
              </span>
            )}
            {insight.season_games != null && insight.season_games > 0 && (
              <span>
                Ssn {insight.season_hits}/{insight.season_games}
              </span>
            )}
          </div>
        ) : null}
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
