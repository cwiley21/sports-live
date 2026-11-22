import { useMemo, useState } from 'react';
import type { PlayerProfile, SplitBucket, StatBlock } from '../../api/client';
import { usePlayerOverview, usePlayerSplits, usePlayerVsOpponent } from '../../hooks/usePlayerQueries';
import { TeamLogo } from '../TeamLogo';
import { teamLogoUrl } from './PlayerHeader';
import { GameLogRows, logColumns } from './GameLogRows';
import { SPORTS } from '../../config/sports';
import { fmtStat, splitCols, statValue, usesTotals, type StatCol } from './playerStats';

const CAREER = 'career';

function StatsTable({
  rows,
  cols,
  firstHeader,
  totals = false,
}: {
  rows: { label: string; games: number; averages: StatBlock; totals?: StatBlock; derived: StatBlock }[];
  cols: StatCol[];
  firstHeader: string;
  totals?: boolean;
}) {
  return (
    <div className="boxscore-scroll">
      <table className="boxscore-table player-table">
        <thead>
          <tr>
            <th className="boxscore-player-col">{firstHeader}</th>
            <th>GP</th>
            {cols.map((c) => (
              <th key={c.key}>{c.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.label}>
              <td className="boxscore-player-col">{r.label}</td>
              <td>{r.games}</td>
              {cols.map((c) => (
                <td key={c.key}>{r.games ? fmtStat(totals ? statValue(c.key, r.derived, r.totals) : statValue(c.key, r.averages, r.derived), c) : '-'}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function SplitsTab({ profile }: { profile: PlayerProfile }) {
  const { sport, espn_id } = profile;
  const available = profile.seasons_available;
  const [seasonSel, setSeasonSel] = useState<string>(
    String(profile.default_season ?? available[0]?.season ?? CAREER),
  );
  const [oppId, setOppId] = useState<string>('');
  const season = seasonSel === CAREER ? undefined : Number(seasonSel);

  const splits = usePlayerSplits(sport, espn_id, season, available.length > 0);
  const vs = usePlayerVsOpponent(sport, espn_id, oppId || null);
  const cols = useMemo(() => splitCols(sport, profile.position_abbr), [sport, profile.position_abbr]);

  // Opponent options come from the overview (same cache entry as the Overview tab; no extra probe).
  const overview = usePlayerOverview(sport, espn_id);
  const opponents = overview.data?.available_opponents ?? [];
  const gameCols = useMemo(() => logColumns(sport, vs.data?.game_log ?? []), [sport, vs.data]);

  if (!available.length) return <div className="muted player-empty">No games stored for this player yet.</div>;

  const s = splits.data;
  const buckets: SplitBucket[] = s
    ? [s.overall, s.last_5, s.last_10, s.home, s.away, s.preseason, s.regular, s.playoffs].map((b) =>
        b === s.preseason ? { ...b, label: SPORTS[sport].preseasonLabel } : b,
      )
    : [];
  const totals = usesTotals(sport);

  return (
    <div className="player-splits">
      <div className="player-toolbar">
        <select
          className="player-select"
          aria-label="Season"
          value={seasonSel}
          onChange={(e) => setSeasonSel(e.target.value)}
        >
          {available.map((x) => (
            <option key={x.season} value={x.season}>
              {x.label}
            </option>
          ))}
          <option value={CAREER}>Career ({available.length} yrs)</option>
        </select>
      </div>

      {splits.isLoading ? (
        <div className="player-skeleton" aria-busy="true" />
      ) : splits.isError || !s ? (
        <div className="error">Could not load splits.</div>
      ) : !s.overall.games ? (
        <div className="muted player-empty">No games for this selection.</div>
      ) : (
        <StatsTable rows={buckets} cols={cols} firstHeader="Split" totals={totals} />
      )}

      <h3 className="player-section-title">vs. Opponent</h3>
      <div className="player-toolbar">
        <select
          className="player-select"
          aria-label="Opponent"
          value={oppId}
          onChange={(e) => setOppId(e.target.value)}
        >
          <option value="">Select opponent...</option>
          {opponents.map((o) => (
            <option key={o.team_id} value={o.team_id}>
              {o.abbr}
            </option>
          ))}
        </select>
        {oppId && (
          <span className="player-opp-inner">
            {(() => {
              const o = opponents.find((x) => x.team_id === oppId);
              return o ? <TeamLogo logo={teamLogoUrl(sport, o.abbr)} abbreviation={o.abbr} size={20} /> : null;
            })()}
          </span>
        )}
      </div>

      {!oppId ? (
        <div className="muted player-empty">Pick an opponent to see this player's history against them.</div>
      ) : vs.isLoading ? (
        <div className="player-skeleton" aria-busy="true" />
      ) : vs.isError || !vs.data ? (
        <div className="error">Could not load matchup history.</div>
      ) : !vs.data.games ? (
        <div className="muted player-empty">No games vs. this team in stored seasons</div>
      ) : (
        <>
          <StatsTable
            rows={[{ label: totals ? 'Total' : 'Average', games: vs.data.games, averages: vs.data.averages, totals: vs.data.totals, derived: vs.data.derived }]}
            totals={totals}
            cols={cols}
            firstHeader="vs."
          />
          <GameLogRows sport={sport} rows={vs.data.game_log} cols={gameCols} />
        </>
      )}
    </div>
  );
}
