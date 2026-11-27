import { useMemo, useState } from 'react';
import { AxQuadrant, teamKey } from '../AxQuadrant';
import { AxLeagueTable, type LeagueColumn, type LeagueRow } from '../AxLeagueTable';
import { AxWindowToggle } from '../AxWindowToggle';
import { signed, valueWithRank } from '../axFormat';
import { useNflLeague } from '../../../hooks/useNflAnalytics';
import { useStandings } from '../../../hooks/useStandings';
import { LeagueError, LeagueLoading, StaleBanner, relativeTime, shortDate } from './leagueShared';
import '../../../styles/Analytics.css';
import '../../../styles/AnalyticsHub.css';

interface NflLeagueViewProps {
  window: 'season' | 'l5';
  onWindow: (w: 'season' | 'l5') => void;
}

const epa = (v: number) => signed(v, 2);

export function NflLeagueView({ window: win, onWindow }: NflLeagueViewProps) {
  const league = useNflLeague(win);
  const standings = useStandings('nfl');
  const [hover, setHover] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  const data = league.data;

  // Client-side join of W-L(-T) by team id; omitted unless the season matches.
  const records = useMemo(() => {
    const s = standings.data;
    if (!s || !data || data.season == null || s.season !== data.season) return null;
    const map = new Map<string, string>();
    for (const c of s.conferences)
      for (const d of c.divisions)
        for (const t of d.teams) map.set(String(t.team_id), t.ties > 0 ? `${t.wins}-${t.losses}-${t.ties}` : `${t.wins}-${t.losses}`);
    return map.size > 0 ? map : null;
  }, [standings.data, data]);

  if (league.isPending) return <div className="ax-hub"><LeagueLoading /></div>;
  if (!data) {
    return (
      <div className="ax-hub">
        <LeagueError message="The league view is unavailable right now." retryLabel="Retry league view" onRetry={() => void league.refetch()} />
      </div>
    );
  }

  if (data.season === null || data.teams.length === 0) {
    return (
      <div className="ax-hub">
        <p className="ax-note hub-status">NFL rankings appear when the {new Date().getFullYear()} season has games.</p>
      </div>
    );
  }

  const teams = data.teams;
  const leader = teams.find((t) => t.net_rank === 1) ?? teams[0];
  const activeId = hover ?? selected;
  const showToggle = data.windows.some((w) => w.id === 'l5');
  const total = data.rank_of;

  const columns: LeagueColumn[] = [
    { key: 'net', header: 'Net' },
    { key: 'off', header: 'Offense', hidePhone: true },
    { key: 'def', header: 'Defense allowed', hidePhone: true },
    ...(records ? [{ key: 'record', header: 'Record' }] : []),
  ];
  const rows: LeagueRow[] = teams.map((t) => ({
    id: t.id,
    rank: t.net_rank,
    teamName: t.team.name,
    teamAbbr: t.abbr,
    logo: t.team.logo,
    logoDark: t.team.logo_dark,
    href: `/teams/nfl/${t.id}`,
    early_sample: t.early_sample,
    cells: {
      net: t.net != null ? valueWithRank(epa(t.net), t.net_rank, total) : null,
      off: t.off_value != null ? valueWithRank(epa(t.off_value), t.off_rank, total) : null,
      def: t.def_value != null ? valueWithRank(epa(t.def_value), t.def_rank, total) : null,
      record: records?.get(String(t.id)) ?? null,
    },
  }));

  return (
    <div className="ax-hub" aria-busy={league.isFetching && league.isPlaceholderData} style={league.isFetching && league.isPlaceholderData ? { opacity: 0.6 } : undefined}>
      {showToggle ? (
        <div className="hub-block" style={{ marginBottom: 16 }}>
          <AxWindowToggle
            windows={data.windows}
            window={data.window}
            onWindow={(w) => onWindow(w === 'l5' ? 'l5' : 'season')}
          />
        </div>
      ) : null}
      {league.isError ? <StaleBanner updatedAt={league.dataUpdatedAt} /> : null}
      <p className="hub-key">EPA = expected points added per play · Net = offense minus defense · Ranks are out of 32, 1st is best</p>

      <section className="hub-quadrant-block">
        <h3 style={{ fontSize: 18, fontWeight: 700, margin: '16px 0 8px' }}>Offense vs defense</h3>
        <AxQuadrant
          variant="hub"
          teams={teams}
          defaultActiveId={leader.id}
          highlightKey={activeId ? teamKey(activeId) : null}
          onHover={(k) => setHover(k ? k.slice(5) : null)}
          onSelect={(k) => setSelected(k.slice(5))}
          xLabel="Offense: EPA per play (right is better)"
          yLabel="Defense: EPA per play allowed (up is better)"
          formatX={epa}
          formatY={epa}
          captions={{
            tl: 'Good defense, weak offense',
            tr: 'Good offense, good defense',
            bl: 'Weak offense, weak defense',
            br: 'Good offense, weak defense',
          }}
          teamHref={(id) => `/teams/nfl/${id}`}
          rankOf={total}
          sampleUnit="plays"
          ariaLabel={`Offense EPA per play against defense EPA per play allowed for ${teams.length} teams. ${leader.abbr} ranks first on net.`}
        />
      </section>

      <section className="hub-block">
        <h3 style={{ fontSize: 18, fontWeight: 700, margin: '0 0 8px' }}>Power ranking</h3>
        <AxLeagueTable
          caption={`NFL power ranking, ${data.season}`}
          columns={columns}
          rows={rows}
          activeId={activeId}
          onActive={setHover}
          focalId={leader.id}
        />
      </section>

      <footer className="ax-footer">
        Updated {relativeTime(league.dataUpdatedAt)}
        {shortDate(data.source_as_of) ? ` · Source as of ${shortDate(data.source_as_of)}` : ''}
        {' · Data: nflverse'}
      </footer>
    </div>
  );
}
