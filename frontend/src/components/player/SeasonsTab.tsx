import { useState } from 'react';
import type { PlayerProfile, PlayerSeasonRow, StatBlock } from '../../api/client';
import { usePlayerSeasons } from '../../hooks/usePlayerQueries';
import { GROUPED_SPORTS, fmtStat, statValue, type StatCol } from './playerStats';

const NBA_COLS: StatCol[] = [
  { key: 'min', label: 'MIN' },
  { key: 'pts', label: 'PTS' },
  { key: 'reb', label: 'REB' },
  { key: 'ast', label: 'AST' },
  { key: 'stl', label: 'STL' },
  { key: 'blk', label: 'BLK' },
  { key: 'tov', label: 'TO' },
  { key: 'fg_pct', label: 'FG%', pct: true },
  { key: 'fg3_pct', label: '3P%', pct: true },
  { key: 'ft_pct', label: 'FT%', pct: true },
  { key: 'plus_minus', label: '+/-' },
];

export function SeasonsTab({ profile }: { profile: PlayerProfile }) {
  const { sport, espn_id } = profile;
  const q = usePlayerSeasons(sport, espn_id);
  const [mode, setMode] = useState<'averages' | 'totals'>('averages');

  if (q.isLoading) return <div className="player-skeleton" aria-busy="true" />;
  if (q.isError) return <div className="error">Could not load seasons.</div>;
  const rows = q.data ?? [];
  if (!rows.length) return <div className="muted player-empty">No stored seasons.</div>;

  const groups = GROUPED_SPORTS[sport];
  if (sport === 'mlb') return <MlbSeasons profile={profile} rows={rows} />;
  let cols: StatCol[];
  if (!groups) {
    cols = NBA_COLS;
  } else {
    const all = groups.flatMap((g) => g.cols);
    cols = all.filter((c) =>
      rows.some((r) => statValue(c.key, r.totals, r.averages) !== null && statValue(c.key, r.totals, r.averages) !== 0),
    );
  }

  const cell = (block: StatBlock, derived: StatBlock, c: StatCol) =>
    fmtStat(c.pct ? statValue(c.key, derived) : statValue(c.key, block, derived), c);

  return (
    <div className="player-seasons">
      <div className="player-toolbar">
        <span className="muted">Regular season</span>
        <div className="player-chips" role="group" aria-label="Averages or totals">
          {(['averages', 'totals'] as const).map((m) => (
            <button
              key={m}
              className={`player-chip ${mode === m ? 'active' : ''}`}
              onClick={() => setMode(m)}
            >
              {m === 'averages' ? 'Averages' : 'Totals'}
            </button>
          ))}
        </div>
      </div>
      <div className="boxscore-scroll">
        <table className="boxscore-table player-table">
          <thead>
            <tr>
              <th className="boxscore-player-col">Season</th>
              <th>GP</th>
              {cols.map((c) => (
                <th key={c.key}>{c.label}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.season}>
                <td className="boxscore-player-col">
                  {r.season_label}
                  {profile.incomplete_seasons.includes(r.season) && (
                    <span className="player-tag" title="Still loading">Partial</span>
                  )}
                </td>
                <td>{r.games_played}</td>
                {cols.map((c) => (
                  <td key={c.key}>{cell(mode === 'totals' ? r.totals : r.averages, r.derived, c)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const k = (key: string, label: string): StatCol => ({ key, label });
const MLB_SEASON_BAT = [k('bat_ab', 'AB'), k('bat_h', 'H'), k('bat_hr', 'HR'), k('bat_rbi', 'RBI'), k('bat_bb', 'BB'), k('bat_so', 'SO'), k('avg', 'AVG'), k('obp', 'OBP'), k('slg', 'SLG'), k('ops', 'OPS')];
const MLB_SEASON_PIT = [k('pit_outs', 'IP'), k('pit_h', 'H'), k('pit_er', 'ER'), k('pit_bb', 'BB'), k('pit_k', 'K'), k('era', 'ERA'), k('whip', 'WHIP')];

function MlbSeasons({ profile, rows }: { profile: PlayerProfile; rows: PlayerSeasonRow[] }) {
  const tables = [
    { title: 'Batting', cols: MLB_SEASON_BAT, gp: 'games_batting', has: (r: PlayerSeasonRow) => r.totals.bat_ab != null },
    { title: 'Pitching', cols: MLB_SEASON_PIT, gp: 'games_pitching', has: (r: PlayerSeasonRow) => r.totals.pit_outs != null },
  ];
  return (
    <div className="player-seasons">
      <div className="player-toolbar">
        <span className="muted">Regular season totals</span>
      </div>
      {tables.map((t) => {
        const trs = rows.filter(t.has);
        if (!trs.length) return null;
        return (
          <div key={t.title}>
            <h3 className="player-section-title">{t.title}</h3>
            <div className="boxscore-scroll">
              <table className="boxscore-table player-table">
                <thead>
                  <tr>
                    <th className="boxscore-player-col">Season</th>
                    <th>GP</th>
                    {t.cols.map((c) => (
                      <th key={c.key}>{c.label}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {trs.map((r) => (
                    <tr key={r.season}>
                      <td className="boxscore-player-col">
                        {r.season_label}
                        {profile.incomplete_seasons.includes(r.season) && (
                          <span className="player-tag" title="Still loading">Partial</span>
                        )}
                      </td>
                      <td>{r.derived[t.gp] ?? r.games_played}</td>
                      {t.cols.map((c) => (
                        <td key={c.key}>{fmtStat(statValue(c.key, r.derived, r.totals), c)}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        );
      })}
    </div>
  );
}
