import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentProps,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import axios from 'axios';
import '../../styles/pages.css';
import '../../styles/PlayerPage.css';
import {
  filterAllowed,
  type MetricRow,
  type NbaTeamPage,
  type SeasonType,
  type WindowId,
} from '../../api/nbaAnalytics';
import { PIN_ERROR_MESSAGE, useNbaPins, useNbaTeam, useSetNbaPins } from '../../hooks/useNbaAnalytics';
import { useAppStore } from '../../store/appStore';
import { pickAccent } from '../../utils/teamColor';
import { TeamLogo, useDataTheme } from '../TeamLogo';
import { AxChip } from '../analytics/AxChip';
import { AxDivergingBar, AxDivergingCaption } from '../analytics/AxDivergingBar';
import { AxLowerThird } from '../analytics/AxLowerThird';
import { AxMetricTable } from '../analytics/AxMetricTable';
import { AxNumeralStrip, AxNumeralTile } from '../analytics/AxNumeralTile';
import { MAX_PINS } from '../analytics/AxPinButton';
import { AxError, AxNotFound, AxSkeleton } from '../analytics/AxStates';
import { AxWindowToggle } from '../analytics/AxWindowToggle';
import { formatDelta, formatValue, rankLine } from '../analytics/axFormat';
import { TeamGamesSections, earlyTeamName } from '../team/TeamGamesSections';
import { useTeamGames } from '../../hooks/useTeamGames';
import { NbaAttribution } from './NbaAttribution';
import { NbaLineups } from './NbaLineups';
import { NbaQuadrant, nbaTeamKey } from './NbaQuadrant';
import { NbaRoster } from './NbaRoster';
import { NbaShotProfile } from './NbaShotProfile';
import { nbaSampleLine, seasonLabelText, seasonOnlyNote, sourceLine } from './nbaFormat';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsNba.css';

// The shared Ax* components are typed against the NFL row shapes. These aliases read the shapes off
// the components themselves, so this file never imports the NFL API module.
type AxTeamRow = ComponentProps<typeof AxDivergingBar>['row'];
type AxWindowOptions = ComponentProps<typeof AxWindowToggle>['windows'];

const WINDOWS: WindowId[] = ['season', 'l5', 'l10'];
const SEASON_TYPES: SeasonType[] = ['REG', 'POST', 'BOTH'];
const TYPE_LABEL: Record<SeasonType, string> = { REG: 'REG', POST: 'POST', BOTH: 'REG + POST' };
const GROUP_TITLE: Record<string, string> = { summary: 'Summary', offense: 'Offense', defense: 'Defense' };
const EMPTY_TEXT = 'Team analytics are not available right now. Check back after the next game day.';
// The backend sends no windows when nothing was played; keep a way back from L5/L10.
const SEASON_WINDOW: AxWindowOptions = [{ id: 'season', text: 'Season', accessible: 'Season', selected: false }];

interface Section {
  id: string;
  title: string | null;
  render: () => ReactNode;
  /** The body renders its own section element and heading (shot profile, lineups). */
  bare?: boolean;
}

const isUsable = (r: MetricRow) => r.status === 'usable' && r.value != null;

const toDirection = (d: string): AxTeamRow['direction'] =>
  d === 'higher_better' || d === 'lower_better' ? d : 'descriptive';

/** NBA row to the shape the shared table, bars and info popover expect (adds the NFL-only fields). */
const toAxTeamRow = (r: MetricRow): AxTeamRow => ({
  ...r,
  side: r.group,
  unit: r.unit || null,
  direction: toDirection(r.direction),
  definition: r.definition || null,
  coverage_text: null,
});

/** One source line per group: the single source of its shown rows, or both when they are mixed. */
function groupSourceLine(rows: MetricRow[]): string {
  const sources = new Set(rows.map((r) => r.source));
  const derived = rows.find((r) => r.source === 'derived');
  if (sources.size === 1) return sourceLine(rows[0].source, rows[0].calc_version);
  return `Source: stats.nba.com and our calculation (v${derived?.calc_version ?? 1}) from ESPN box scores.`;
}

const rankOrderOf = (r: MetricRow): 'best_first' | 'highest_first' =>
  r.rank_order === 'highest_first' ? 'highest_first' : 'best_first';

export function NbaTeamAnalytics({ teamId }: { teamId: string }) {
  const navigate = useNavigate();
  const theme = useDataTheme();
  const [params, setParams] = useSearchParams();
  const authed = useAppStore((s) => s.authStatus === 'authenticated');
  const pinsQuery = useNbaPins('team');
  const setPins = useSetNbaPins('team');

  // URL params are whitelisted before use (T-14-72); the server validates the team id again.
  const wParam = params.get('w') as WindowId | null;
  const stParam = params.get('st') as SeasonType | null;
  const seasonNum = Number(params.get('season'));
  const window: WindowId = wParam && WINDOWS.includes(wParam) ? wParam : 'season';
  const seasonType: SeasonType = stParam && SEASON_TYPES.includes(stParam) ? stParam : 'REG';
  const season = Number.isInteger(seasonNum) && seasonNum >= 2000 && seasonNum <= 2100 ? seasonNum : null;
  const validTeam = /^[0-9]{1,6}$/.test(teamId);
  const setParam = useCallback(
    (key: string, value: string | null) =>
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (value == null) next.delete(key);
          else next.set(key, value);
          return next;
        },
        { replace: true },
      ),
    [setParams],
  );

  const q = useNbaTeam('nba', validTeam ? teamId : undefined, { season, seasonType, window });
  // Same cache entry as the schedule section; used for the early header while analytics loads.
  const gamesQ = useTeamGames('nba', teamId, null, validTeam);

  const [highlightKey, setHighlightKey] = useState<string | null>(null);
  const [announce, setAnnounce] = useState('');
  const locked = useRef<string | null>(null);
  const clear = useCallback(() => {
    locked.current = null;
    setHighlightKey(null);
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') clear();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [clear]);

  // keepPreviousData can hold another team's payload; only this team's analytics count as current.
  const data = q.data && String(q.data.team.id) === teamId ? q.data : undefined;
  // Every row list passes the source allow-list again (T-14-73), then only usable rows are kept.
  const rows = useMemo(
    () => filterAllowed((data?.groups ?? []).flatMap((g) => filterAllowed(g.rows))).filter(isUsable),
    [data],
  );
  const onHover = useCallback((key: string | null) => {
    if (!locked.current) setHighlightKey(key);
  }, []);
  const onSelect = useCallback(
    (key: string) => {
      if (locked.current === key) return clear();
      locked.current = key;
      setHighlightKey(key);
      const r = rows.find((x) => x.key === key);
      const t = data?.teams.find((x) => nbaTeamKey(x.id) === key);
      if (r) setAnnounce(`${r.label}: ${formatValue(r.value, r.format)}, ${rankLine(r.rank, r.rank_of, rankOrderOf(r))}`);
      else if (t) setAnnounce(`${t.team.name}: offense rank ${t.off_rank ?? 'n/a'}, defense rank ${t.def_rank ?? 'n/a'}`);
    },
    [rows, data, clear],
  );

  if (!validTeam) return <AxNotFound message="Team not found" />;
  if (q.isError && !data && axios.isAxiosError(q.error) && q.error.response?.status === 404) {
    return <AxNotFound message="Team not found" />;
  }
  const earlyName = earlyTeamName(gamesQ.data, teamId);

  // Schedule, roster slot and results render on their own queries; only analytics waits. These
  // slots start in their loading/error state and are replaced once this team's analytics arrive.
  let header: ReactNode = earlyName ? <h1 className="ax-section__title">{earlyName}</h1> : null;
  let roster: ReactNode = q.isError
    ? <AxError message="Could not load the roster. Check your connection and try again." onRetry={() => void q.refetch()} />
    : <p className="ax-note" aria-busy="true">Loading roster</p>;
  let analytics: ReactNode = q.isError
    ? <AxError message="Could not load team analytics. Check your connection and try again." onRetry={() => void q.refetch()} />
    : <AxSkeleton label="Loading team analytics" />;
  let accent: string | null = null;
  let live = announce;

  if (data) {
    const pinned = (authed ? pinsQuery.data : undefined) ?? data.pinned_keys;
    const togglePin = (key: string) => {
      if (pinned.includes(key)) setPins.mutate(pinned.filter((k) => k !== key));
      else if (pinned.length < MAX_PINS) setPins.mutate([...pinned, key]);
    };

    const ctx: Ctx = {
      data,
      accent: pickAccent(data.team.color, data.team.alternate_color, theme),
      rows,
      pinned,
      canPin: authed,
      togglePin,
      pinError: setPins.isError,
      highlightKey,
      onHover,
      onSelect,
      window,
      seasonType,
      onWindow: (w) => setParam('w', w === 'season' ? null : w),
      onSeason: (s) => setParam('season', String(s)),
      onSeasonType: (t) => setParam('st', t === 'REG' ? null : t),
    };
    accent = ctx.accent;

    const windowText = data.windows.find((w) => w.id === window)?.accessible;
    const seasonText = seasonLabelText(data.season_label, data.season);
    live = announce || (windowText && !q.isFetching ? `Showing ${windowText}, ${seasonText}` : '');

    const all = buildSections(ctx);
    const wrap = (s: Section) => {
      const body = s.render();
      if (!body) return null;
      if (s.bare) return <Fragment key={s.id}>{body}</Fragment>;
      return (
        <section key={s.id} className="ax-section" aria-label={s.title ?? undefined}>
          {s.title ? <h2 className="ax-section__title">{s.title}</h2> : null}
          {body}
        </section>
      );
    };
    const headerSection = all.find((s) => s.id === 'header');
    const rosterSection = all.find((s) => s.id === 'roster');
    header = headerSection ? wrap(headerSection) : null;
    roster = rosterSection?.render() ?? <p className="ax-note">Roster not available.</p>;
    analytics = all.filter((s) => s.id !== 'header' && s.id !== 'roster').map(wrap);
  }

  // One tree for the loading and loaded states: TeamGamesSections keeps its position, so the
  // analytics disclosure and keyboard focus survive analytics resolving. The log season is the URL
  // season, else the analytics default season; it shows loading until that is known, and falls
  // back to the server current season if analytics fails.
  return (
    <div
      className={data ? 'player-page ax-root axn-root' : 'player-page'}
      aria-busy={data ? q.isFetching : undefined}
      style={accent ? ({ '--ax-accent': accent } as CSSProperties) : undefined}
    >
      <button type="button" onClick={() => navigate(-1)} className="back-btn">
        ← Back
      </button>
      {header}
      <TeamGamesSections
        key="games"
        sport="nba"
        teamId={teamId}
        logSeason={season ?? data?.season ?? null}
        logPending={season == null && !data && !q.isError}
        roster={roster}
        analytics={analytics}
      />
      <div className="ax-sr-only" aria-live="polite">
        {live}
      </div>
    </div>
  );
}

interface Ctx {
  data: NbaTeamPage;
  accent: string;
  rows: MetricRow[];
  pinned: string[];
  canPin: boolean;
  togglePin: (key: string) => void;
  pinError: boolean;
  highlightKey: string | null;
  onHover: (key: string | null) => void;
  onSelect: (key: string) => void;
  window: WindowId;
  seasonType: SeasonType;
  onWindow: (w: WindowId) => void;
  onSeason: (s: number) => void;
  onSeasonType: (t: SeasonType) => void;
}

function buildSections(c: Ctx): Section[] {
  const { data, rows } = c;
  const usable = data.has_usable_group && rows.length > 0;
  const seasonText = seasonLabelText(data.season_label, data.season);
  const subtitle = `NBA · ${seasonText} ${TYPE_LABEL[c.seasonType]}`.replace(/\s+/g, ' ').trim();
  const axRows = rows.map(toAxTeamRow);

  // The API lists pinned keys first, then Net rating, Offensive, Defensive and Pace; only rows with a
  // same-source league reference qualify, so a tile is never padded.
  const tileKeys = [...new Set([...c.pinned, ...data.tile_keys])];
  const tiles = tileKeys
    .map((k) => rows.find((r) => r.key === k))
    .filter((r): r is MetricRow => !!r && r.delta != null && r.league_avg != null)
    .slice(0, 4);

  const tables = data.groups
    .map((g) => {
      const shown = filterAllowed(g.rows).filter(isUsable);
      return {
        id: g.key,
        title: `${GROUP_TITLE[g.key] ?? g.label} · ${shown.length ? groupSourceLine(shown) : ''}`,
        rows: shown.map(toAxTeamRow),
      };
    })
    .filter((t) => t.rows.length > 0);
  const barRows = axRows.filter((r) => r.z != null);
  const hasQuadrant = data.teams.some((t) => t.usable && t.off_value != null && t.def_value != null);
  const hasRoster = data.roster.some((g) => g.rows.length > 0);
  const note = seasonOnlyNote(data.season_only_groups);
  const windows = data.windows.map((w) => ({ ...w, selected: w.selected ?? false }));

  return [
    {
      id: 'header',
      title: null,
      render: () => (
        <AxLowerThird
          accent={c.accent}
          title={data.team.name}
          subtitle={subtitle}
          media={<TeamLogo logo={data.team.logo} logoDark={data.team.logo_dark} abbreviation={data.team.abbr} size={40} />}
          controls={
            <AxWindowToggle
              windows={windows.length > 0 || c.window === 'season' ? windows : SEASON_WINDOW}
              window={c.window}
              onWindow={c.onWindow}
              seasons={data.seasons}
              season={data.season}
              onSeason={c.onSeason}
              seasonType={c.seasonType}
              onSeasonType={c.onSeasonType}
            />
          }
        />
      ),
    },
    {
      id: 'empty',
      title: null,
      render: () => (usable ? null : <p className="ax-note ax-empty" role="status">{EMPTY_TEXT}</p>),
    },
    {
      id: 'tiles',
      title: null,
      render: () =>
        usable && tiles.length > 0 ? (
          <AxNumeralStrip>
            {tiles.map((r, i) => (
              <AxNumeralTile
                key={r.key}
                index={i}
                lead={i === 0}
                value={formatValue(r.value, r.format)}
                caption={r.label}
                sample={nbaSampleLine(r.n, r.n_unit)}
                reference={
                  <AxChip
                    delta={formatDelta(r.delta, r.format)}
                    versus="league"
                    rank={rankLine(r.rank, r.rank_of, rankOrderOf(r)) || undefined}
                  />
                }
              />
            ))}
          </AxNumeralStrip>
        ) : null,
    },
    {
      id: 'tendencies',
      title: 'Tendencies',
      render: () =>
        usable && tables.length > 0 ? (
          <>
            {data.takeaways.t4 ? <p className="ax-takeaway">{data.takeaways.t4}</p> : null}
            <AxMetricTable
              variant="team"
              groups={tables}
              highlightKey={c.highlightKey}
              onHighlight={c.onHover}
              onSelect={c.onSelect}
              pinned={c.pinned}
              canPin={c.canPin}
              onTogglePin={c.togglePin}
            />
            {c.pinError ? <p className="ax-note" role="alert">{PIN_ERROR_MESSAGE}</p> : null}
          </>
        ) : null,
    },
    {
      id: 'diverging',
      title: 'Tendencies vs league',
      render: () =>
        usable && barRows.length > 0 ? (
          <>
            {['directional', 'descriptive'].map((kind) => {
              const group = barRows.filter((r) => (r.direction === 'descriptive') === (kind === 'descriptive'));
              return group.length ? (
                <div key={kind}>
                  <AxDivergingCaption descriptive={kind === 'descriptive'} />
                  {group.map((r) => (
                    <AxDivergingBar
                      key={r.key}
                      row={r}
                      metricKey={r.key}
                      highlighted={c.highlightKey === r.key}
                      onHover={c.onHover}
                      onSelect={c.onSelect}
                    />
                  ))}
                </div>
              ) : null;
            })}
          </>
        ) : null,
    },
    {
      id: 'quadrant',
      title: 'Offense vs defense, all 30 teams',
      render: () =>
        usable && hasQuadrant ? (
          <>
            {data.takeaways.t5 ? <p className="ax-takeaway">{data.takeaways.t5}</p> : null}
            <NbaQuadrant
              teams={filterAllowed(data.teams)}
              selectedId={data.team.id}
              highlightKey={c.highlightKey}
              onHover={c.onHover}
              onSelect={c.onSelect}
            />
          </>
        ) : null,
    },
    {
      id: 'shots',
      title: null,
      bare: true,
      render: () => (
        <NbaShotProfile
          shots={data.shots}
          entity="team"
          name={data.team.name}
          season={seasonText}
          accent={c.accent}
          takeaway={data.takeaways.ts1}
        />
      ),
    },
    {
      id: 'lineups',
      title: null,
      bare: true,
      render: () => <NbaLineups lineups={data.lineups} title="Lineups" />,
    },
    {
      id: 'roster',
      title: 'Roster',
      render: () => (hasRoster ? <NbaRoster groups={data.roster} /> : null),
    },
    {
      id: 'attribution',
      title: null,
      bare: true,
      render: () => (
        <>
          {note ? <p className="ax-note">{note}</p> : null}
          <NbaAttribution nbaStats={data.attribution.nba_stats} derivedVersion={data.attribution.derived_calc_version} />
        </>
      ),
    },
  ];
}
