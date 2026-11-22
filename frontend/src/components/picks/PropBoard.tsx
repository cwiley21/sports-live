import { useMemo, useState } from 'react';
import { propsAPI, type PlayerProp } from '../../api/client';
import type { SportId } from '../../config/sports';
import { useGameProps } from '../../hooks/useOddsQuery';
import { StatChips } from './StatChips';
import { PropRow } from './PropRow';

interface PropBoardProps {
  sport: SportId;
  gameId: string;
  locked: boolean;
  onTap: (prop: PlayerProp, pick: 'more' | 'less') => void;
}

export function PropBoard({ sport, gameId, locked, onTap }: PropBoardProps) {
  const query = useGameProps(sport, gameId);
  const [stat, setStat] = useState<string | null>(null);
  const [search, setSearch] = useState('');

  const props = useMemo(() => {
    const seen = new Set<string>();
    return (query.data ?? []).filter((p) => {
      if (!(p.line > 0) || p.sgp_supported === false) return false;
      const key = `${p.player_name}|${p.stat_type}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }, [query.data]);

  const statTypes = useMemo(() => Array.from(new Set(props.map((p) => p.stat_type))), [props]);

  const grouped = useMemo(() => {
    const q = search.trim().toLowerCase();
    const teams = new Map<string, Map<string, PlayerProp[]>>();
    props
      .filter((p) => (stat === null || p.stat_type === stat) && (!q || p.player_name.toLowerCase().includes(q)))
      .forEach((p) => {
        const team = p.team || 'Other';
        if (!teams.has(team)) teams.set(team, new Map());
        const players = teams.get(team)!;
        if (!players.has(p.player_name)) players.set(p.player_name, []);
        players.get(p.player_name)!.push(p);
      });
    return Array.from(teams.entries()).sort(([a], [b]) => a.localeCompare(b));
  }, [props, stat, search]);

  if (query.isPending) return <div className="loading">Loading props...</div>;
  if (query.isError) return <div className="error">Unable to load props.</div>;
  if (props.length === 0) {
    return (
      <div className="empty-state">
        <p>No props available</p>
        <button
          className="submit-btn"
          onClick={async () => {
            await propsAPI.refreshProps(sport, gameId);
            query.refetch();
          }}
        >
          Refresh Props
        </button>
      </div>
    );
  }

  return (
    <div className="prop-board">
      <input
        type="search"
        className="prop-search"
        placeholder="Search players"
        aria-label="Search players"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      <StatChips statTypes={statTypes} value={stat} onChange={setStat} />
      {grouped.length === 0 && (
        <div className="empty-state">
          <p>No matching props</p>
        </div>
      )}
      {grouped.map(([team, players]) => (
        <section key={team} className="board-team">
          <h3 className="board-team-title">{team}</h3>
          {Array.from(players.entries()).map(([name, rows]) => (
            <div key={name} className="board-player">
              {rows.map((prop, i) => (
                <PropRow key={prop.id} sport={sport} prop={prop} disabled={locked} showPlayer={i === 0} onTap={onTap} />
              ))}
            </div>
          ))}
        </section>
      ))}
    </div>
  );
}
