import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { usePlayerSearch } from '../../hooks/usePlayerQueries';
import { useNflTeams } from '../../hooks/useNflAnalytics';
import type { PlayerSearchHit } from '../../api/client';
import type { TeamInfo } from '../../api/nflAnalytics';
import { SPORTS } from '../../config/sports';
import { preloadTeamPage } from '../../routes/lazyPages';
import '../../styles/PlayerSearch.css';

const MAX_TEAMS = 4;

type Hit = { kind: 'team'; team: TeamInfo } | { kind: 'player'; player: PlayerSearchHit };

function initials(name: string) {
  return name
    .split(' ')
    .filter(Boolean)
    .slice(0, 2)
    .map((n) => n[0])
    .join('')
    .toUpperCase();
}

const fold = (s: string) => s.toLowerCase().replace(/[^a-z0-9 ]/g, '').trim();

/** Common fan nicknames by team abbreviation. */
const NICKNAMES: Record<string, string[]> = {
  SF: ['niners'],
  NE: ['pats'],
  TB: ['bucs'],
  JAX: ['jags'],
  MIA: ['phins', 'fins'],
  SEA: ['hawks'],
  PHI: ['birds'],
  LV: ['oakland'],
  LAC: ['bolts', 'san diego'],
  LAR: ['st louis'],
  WSH: ['washington'],
  NYG: ['big blue', 'gmen'],
};

/**
 * Teams matching the query, best first: exact abbreviation ("chi"), then an abbreviation or a
 * word of the name starting with the query ("ny", "bears", "new"), then the query anywhere.
 */
export function matchTeams(teams: TeamInfo[], query: string): TeamInfo[] {
  const q = fold(query);
  if (q.length < 2) return [];
  const scored: { team: TeamInfo; score: number }[] = [];
  for (const team of teams) {
    const name = fold(team.name);
    const abbr = team.abbr.toLowerCase();
    let score = -1;
    if (abbr === q) score = 0;
    else if (
      abbr.startsWith(q) ||
      name.split(' ').some((w) => w.startsWith(q)) ||
      name.startsWith(q) ||
      (NICKNAMES[team.abbr] ?? []).some((n) => n.startsWith(q))
    )
      score = 1;
    else if (name.includes(q)) score = 2;
    if (score >= 0) scored.push({ team, score });
  }
  scored.sort((a, b) => a.score - b.score || a.team.name.localeCompare(b.team.name));
  return scored.slice(0, MAX_TEAMS).map((s) => s.team);
}

export function PlayerSearch() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [input, setInput] = useState('');
  const [q, setQ] = useState('');
  const [active, setActive] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const t = setTimeout(() => setQ(input.trim()), 250);
    return () => clearTimeout(t);
  }, [input]);

  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);

  const { data, isFetching } = usePlayerSearch(q);
  // Teams match on every keystroke (local filter), so they appear before the player request returns.
  const teamsQuery = useNflTeams(open);
  const players: PlayerSearchHit[] = q.length >= 2 ? (data ?? []) : [];
  const teams = useMemo(() => matchTeams(teamsQuery.data ?? [], input), [teamsQuery.data, input]);
  const hits: Hit[] = useMemo(
    () => [
      ...teams.map((team) => ({ kind: 'team' as const, team })),
      ...players.map((player) => ({ kind: 'player' as const, player })),
    ],
    [teams, players],
  );

  useEffect(() => setActive(0), [q]);
  useEffect(() => {
    if (teams.length) void preloadTeamPage();
  }, [teams.length]);

  const close = () => {
    setOpen(false);
    setInput('');
    setQ('');
  };

  const select = (h: Hit) => {
    close();
    if (h.kind === 'team') navigate(`/teams/nfl/${h.team.id}`);
    else navigate(`/players/${h.player.sport}/${h.player.espn_id}`);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') {
      close();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActive((a) => Math.min(a + 1, Math.max(hits.length - 1, 0)));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === 'Enter' && hits[active]) {
      e.preventDefault();
      select(hits[active]);
    }
  };

  const pending = input.trim() !== q || isFetching;

  return (
    <div className="psearch" ref={rootRef}>
      <button
        type="button"
        className="psearch-btn"
        aria-label="Search players and teams"
        aria-expanded={open}
        onClick={() => (open ? close() : setOpen(true))}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <circle cx="11" cy="11" r="7" />
          <line x1="16.5" y1="16.5" x2="21" y2="21" />
        </svg>
      </button>
      {open && (
        <div className="psearch-pop" role="dialog" aria-label="Search players and teams">
          <input
            ref={inputRef}
            className="psearch-input"
            type="text"
            placeholder="Search players and teams..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            role="combobox"
            aria-expanded={hits.length > 0}
            aria-controls="psearch-list"
            aria-activedescendant={hits[active] ? `psearch-opt-${active}` : undefined}
          />
          {input.trim().length >= 2 && (
            <ul className="psearch-list" id="psearch-list" role="listbox">
              {hits.map((h, i) => (
                <li
                  key={h.kind === 'team' ? `team-${h.team.id}` : `${h.player.sport}-${h.player.espn_id}`}
                  id={`psearch-opt-${i}`}
                  role="option"
                  aria-selected={i === active}
                  className={`psearch-row ${i === active ? 'active' : ''}`}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => select(h)}
                >
                  {h.kind === 'team' ? (
                    <>
                      {h.team.logo ? (
                        <img className="psearch-head psearch-logo" src={h.team.logo} alt="" loading="lazy" />
                      ) : (
                        <span className="psearch-head psearch-initials">{h.team.abbr}</span>
                      )}
                      <span className="psearch-main">
                        <span className="psearch-name">{h.team.name}</span>
                        <span className="psearch-sub">Team · {h.team.abbr}</span>
                      </span>
                      <span className="psearch-tag">{SPORTS.nfl.label}</span>
                    </>
                  ) : (
                    <>
                      {h.player.headshot_url ? (
                        <img className="psearch-head" src={h.player.headshot_url} alt="" loading="lazy" />
                      ) : (
                        <span className="psearch-head psearch-initials">{initials(h.player.name)}</span>
                      )}
                      <span className="psearch-main">
                        <span className="psearch-name">{h.player.name}</span>
                        <span className="psearch-sub">
                          {[h.player.current_team_abbr, h.player.position_abbr].filter(Boolean).join(' · ')}
                        </span>
                      </span>
                      <span className="psearch-tag">{SPORTS[h.player.sport].label}</span>
                    </>
                  )}
                </li>
              ))}
              {hits.length === 0 && (
                <li className="psearch-empty">{pending ? 'Searching...' : 'No players or teams found'}</li>
              )}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
