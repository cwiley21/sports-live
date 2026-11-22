import { useMemo, useState } from 'react';
import type { PlayerProfile } from '../../api/client';
import { usePlayerGameLog } from '../../hooks/usePlayerQueries';
import { SPORTS } from '../../config/sports';
import { GameLogRows, logColumns } from './GameLogRows';

type Filter = 'all' | 1 | 2 | 3;
const filtersFor = (preseasonLabel: string): { id: Filter; label: string }[] => [
  { id: 'all', label: 'All' },
  { id: 2, label: 'Regular' },
  { id: 3, label: 'Playoffs' },
  { id: 1, label: preseasonLabel },
];

export function GameLogTab({ profile }: { profile: PlayerProfile }) {
  const { sport, espn_id } = profile;
  const available = profile.seasons_available;
  const [season, setSeason] = useState<number | null>(profile.default_season ?? available[0]?.season ?? null);
  const [filter, setFilter] = useState<Filter>('all');
  const q = usePlayerGameLog(sport, espn_id, season);

  const rows = q.data ?? [];
  const shown = useMemo(
    () => (filter === 'all' ? rows : rows.filter((r) => r.season_type === filter)),
    [rows, filter],
  );

  const cols = useMemo(() => logColumns(sport, rows), [sport, rows]);

  if (!available.length) return <div className="muted player-empty">No games stored for this player yet.</div>;

  const onFallback = profile.fallback && season === profile.default_season;

  return (
    <div className="player-gamelog">
      <div className="player-toolbar">
        <select
          className="player-select"
          aria-label="Season"
          value={season ?? ''}
          onChange={(e) => setSeason(Number(e.target.value))}
        >
          {available.map((s) => (
            <option key={s.season} value={s.season}>
              {s.label}
            </option>
          ))}
        </select>
        <div className="player-chips" role="group" aria-label="Game type">
          {filtersFor(SPORTS[sport].preseasonLabel).map((f) => (
            <button
              key={String(f.id)}
              className={`player-chip ${filter === f.id ? 'active' : ''}`}
              onClick={() => setFilter(f.id)}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>
      {onFallback && (
        <div className="player-fallback-note muted">Showing {profile.season_label} - no games this season</div>
      )}
      {season != null && profile.incomplete_seasons.includes(season) && (
        <div className="player-fallback-note muted">Partial season (still loading)</div>
      )}

      {q.isLoading ? (
        <div className="player-skeleton" aria-busy="true" />
      ) : q.isError ? (
        <div className="error">Could not load game log.</div>
      ) : !shown.length ? (
        <div className="muted player-empty">No games for this selection.</div>
      ) : (
        <GameLogRows sport={sport} rows={shown} cols={cols} />
      )}
    </div>
  );
}
