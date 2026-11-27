import { useState } from 'react';
import { AxQuadrant, teamKey } from '../AxQuadrant';
import { AxLeagueTable, LeaderTable, type LeagueColumn, type LeagueRow } from '../AxLeagueTable';
import { formatValue, signed, valueWithRank } from '../axFormat';
import { nbaSampleLine } from '../../nba/nbaFormat';
import { useNbaLeague } from '../../../hooks/useNbaAnalytics';
import type { LeaderCategory } from '../../../api/nbaAnalytics';
import { LeagueError, LeagueLoading, StaleBanner, relativeTime, shortDate } from './leagueShared';
import '../../../styles/Analytics.css';
import '../../../styles/AnalyticsHub.css';

const rating = (v: number) => formatValue(v, 'rating');
const net1 = (v: number) => signed(v, 1);

const HEADINGS: Record<LeaderCategory['key'], { title: string; stat: string }> = {
  ppg: { title: 'Points per game', stat: 'PTS' },
  ts_pct: { title: 'True shooting (TS%)', stat: 'TS%' },
  apg: { title: 'Assists per game', stat: 'AST' },
  rpg: { title: 'Rebounds per game', stat: 'REB' },
};
const ORDER: LeaderCategory['key'][] = ['ppg', 'ts_pct', 'apg', 'rpg'];

const leaderValue = (c: LeaderCategory, v: number | null) =>
  v == null ? null : c.format === 'percent1' ? `${(v * 100).toFixed(1)}%` : v.toFixed(1);

export function NbaLeagueView() {
  const league = useNbaLeague('season');
  const [hover, setHover] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const data = league.data;

  if (league.isPending) {
    return (
      <div className="ax-hub">
        <LeagueLoading />
      </div>
    );
  }
  if (!data) {
    return (
      <div className="ax-hub">
        <LeagueError
          message="The league view is unavailable right now."
          retryLabel="Retry league view"
          onRetry={() => void league.refetch()}
        />
      </div>
    );
  }
  if (data.season === null || data.teams.length === 0) {
    return (
      <div className="ax-hub">
        <p className="ax-note hub-status">NBA rankings appear when the {new Date().getFullYear()} season has games.</p>
      </div>
    );
  }

  const teams = data.teams;
  const leader = teams.find((t) => t.net_rank === 1) ?? teams[0];
  const activeId = hover ?? selected;
  const total = data.rank_of;
  const seasonText = data.season_label ?? String(data.season);
  const busy = league.isFetching && league.isPlaceholderData;

  const columns: LeagueColumn[] = [
    { key: 'net', header: 'Net rating' },
    { key: 'off', header: 'Offensive rating', hidePhone: true },
    { key: 'def', header: 'Defensive rating', hidePhone: true },
  ];
  const rows: LeagueRow[] = teams.map((t) => ({
    id: t.id,
    rank: t.net_rank,
    teamName: t.team.name,
    teamAbbr: t.abbr,
    logo: t.team.logo,
    logoDark: t.team.logo_dark,
    href: `/teams/nba/${t.id}`,
    early_sample: t.early_sample,
    cells: {
      net: t.net != null ? valueWithRank(net1(t.net), t.net_rank, total) : null,
      off: t.off_value != null ? valueWithRank(rating(t.off_value), t.off_rank, total) : null,
      def: t.def_value != null ? valueWithRank(rating(t.def_value), t.def_rank, total) : null,
    },
  }));

  const cats = ORDER.map((k) => data.leaders?.categories.find((c) => c.key === k)).filter(
    (c): c is LeaderCategory => !!c,
  );
  const sourceText =
    data.source === 'derived' ? 'Calculated from game results' : data.source === 'nba_stats' ? 'Source: NBA stats' : '';
  const asOf = shortDate(data.source_as_of);

  return (
    <div className="ax-hub" aria-busy={busy} style={busy ? { opacity: 0.6 } : undefined}>
      {league.isError ? <StaleBanner updatedAt={league.dataUpdatedAt} /> : null}
      <p className="hub-key">
        ORtg / DRtg = points scored / allowed per 100 possessions · Net rating = ORtg minus DRtg · TS% = true shooting ·
        Ranks are out of 30, 1st is best
      </p>
      <p className="hub-key">
        Showing the {seasonText} regular season: the latest season with at least 20 games for every team.
      </p>

      <section className="hub-quadrant-block">
        <h3 style={{ fontSize: 18, fontWeight: 700, margin: '16px 0 8px' }}>Offensive vs defensive rating</h3>
        <AxQuadrant
          variant="hub"
          teams={teams}
          defaultActiveId={leader.id}
          highlightKey={activeId ? teamKey(activeId) : null}
          onHover={(k) => setHover(k ? k.slice(5) : null)}
          onSelect={(k) => setSelected(k.slice(5))}
          xLabel="Offensive rating (ORtg), points per 100 possessions (right is better)"
          yLabel="Defensive rating (DRtg), points allowed per 100 possessions (up is better)"
          formatX={rating}
          formatY={rating}
          captions={{
            tl: 'Good defense, weak offense',
            tr: 'Good offense, good defense',
            bl: 'Weak offense, weak defense',
            br: 'Good offense, weak defense',
          }}
          teamHref={(id) => `/teams/nba/${id}`}
          rankOf={total}
          sampleUnit="possessions"
          sampleText={nbaSampleLine}
          ariaLabel={`Offensive rating against defensive rating allowed, in points per 100 possessions, for ${teams.length} teams. ${leader.abbr} ranks first on net rating.`}
        />
      </section>

      <section className="hub-block">
        <h3 style={{ fontSize: 18, fontWeight: 700, margin: '0 0 8px' }}>Team ratings</h3>
        <AxLeagueTable
          caption={`NBA team ratings, ${seasonText}`}
          columns={columns}
          rows={rows}
          activeId={activeId}
          onActive={setHover}
          focalId={leader.id}
        />
      </section>

      <section className="hub-block">
        <h3 style={{ fontSize: 18, fontWeight: 700, margin: '0 0 8px' }}>League leaders</h3>
        {data.leaders && cats.length > 0 ? (
          <>
            <p className="hub-floor">{data.leaders.floor_text}</p>
            <div className="hub-leaders">
              {cats.map((c) => (
                <div key={c.key}>
                  <h4 style={{ fontSize: 15, fontWeight: 700, margin: '0 0 8px' }}>{HEADINGS[c.key].title}</h4>
                  <LeaderTable
                    caption={`${HEADINGS[c.key].title}, ${seasonText}`}
                    statHeader={HEADINGS[c.key].stat}
                    rankOf={c.rank_of}
                    rows={c.rows.map((r) => ({
                      id: `${c.key}-${r.espn_id ?? r.player_id ?? r.name}-${r.rank}`,
                      rank: r.rank,
                      name: r.name,
                      playerId: r.espn_id,
                      teamAbbr: r.team_abbr,
                      value: leaderValue(c, r.value),
                    }))}
                  />
                </div>
              ))}
            </div>
          </>
        ) : (
          <LeagueError
            message="Leaders are unavailable right now."
            retryLabel="Retry leaders"
            onRetry={() => void league.refetch()}
          />
        )}
      </section>

      <footer className="ax-footer">
        Updated {relativeTime(league.dataUpdatedAt)}
        {asOf ? ` · Source as of ${asOf}` : ''}
        {sourceText ? ` · ${sourceText}` : ''}
      </footer>
    </div>
  );
}
