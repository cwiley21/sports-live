import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import axios from 'axios';
import '../styles/pages.css';
import '../styles/PlayerPage.css';
import type { SeasonType, TeamPage as TeamPageData, TeamRow, TendencyRow, WindowId } from '../api/nflAnalytics';
import { PIN_ERROR_MESSAGE, usePins, useSetPins, useTeamAnalytics } from '../hooks/useNflAnalytics';
import { useTeamGames } from '../hooks/useTeamGames';
import { useAppStore } from '../store/appStore';
import { pickAccent } from '../utils/teamColor';
import { TeamLogo, useDataTheme } from '../components/TeamLogo';
import { AxAttribution } from '../components/analytics/AxAttribution';
import { AxChip } from '../components/analytics/AxChip';
import { AxDivergingBar, AxDivergingCaption } from '../components/analytics/AxDivergingBar';
import { AxLowerThird } from '../components/analytics/AxLowerThird';
import { AxMetricTable } from '../components/analytics/AxMetricTable';
import { AxNumeralStrip, AxNumeralTile } from '../components/analytics/AxNumeralTile';
import { MAX_PINS } from '../components/analytics/AxPinButton';
import { AxQuadrant } from '../components/analytics/AxQuadrant';
import { AxError, AxNotFound, AxSkeleton } from '../components/analytics/AxStates';
import { AxWindowToggle } from '../components/analytics/AxWindowToggle';
import { AxTendencies } from '../components/analytics/AxTendencies';
import { PassRushTeamSection } from '../components/analytics/passRush/PassRushTeamSection';
import { parsePrs } from '../components/analytics/passRush/prsParam';
import { parseCov, parseCsn, writeCov, writeCsn } from '../components/analytics/passRush/coverageParam';
import { FieldViewTeamSection } from '../components/analytics/fieldViews/FieldViewTeamSection';
import { parseGsn, parseZsn, writeGsn, writeZsn } from '../components/analytics/fieldViews/fieldViewParam';
import { TeamRoster } from '../components/analytics/TeamRoster';
import { TeamGamesSections, earlyTeamName } from '../components/team/TeamGamesSections';
import { TeamRatingTrajectory } from '../components/team/TeamRatingTrajectory';
import { NbaTeamAnalytics } from '../components/nba/NbaTeamAnalytics';
import { formatDelta, formatValue, rankLine, sampleLine } from '../components/analytics/axFormat';
import '../styles/Analytics.css';

const WINDOWS: WindowId[] = ['season', 'l5', 'l10'];
const SEASON_TYPES: SeasonType[] = ['REG', 'POST', 'BOTH'];
const TYPE_LABEL: Record<SeasonType, string> = { REG: 'Regular season', POST: 'Postseason', BOTH: 'Both' };
// season_only_note is a flag from the API; the sentence is fixed copy.
const SEASON_ONLY = 'Some metrics are available for the whole season only.';

interface Section {
  id: string;
  title: string | null;
  render: () => ReactNode;
}

export function TeamPage({ sport, teamId }: { sport: string; teamId: string }) {
  const navigate = useNavigate();
  const theme = useDataTheme();
  const [params, setParams] = useSearchParams();
  const authed = useAppStore((s) => s.authStatus === 'authenticated');
  const pinsQuery = usePins('team');
  const setPins = useSetPins('team');

  // URL params are whitelisted before use (T-12-61).
  const wParam = params.get('w') as WindowId | null;
  const stParam = params.get('st') as SeasonType | null;
  const seasonNum = Number(params.get('season'));
  const window: WindowId = wParam && WINDOWS.includes(wParam) ? wParam : 'season';
  const seasonType: SeasonType = stParam && SEASON_TYPES.includes(stParam) ? stParam : 'REG';
  const season = Number.isInteger(seasonNum) && seasonNum >= 1999 && seasonNum <= 2100 ? seasonNum : null;
  const validTeam = sport === 'nfl' && /^[0-9]{1,6}$/.test(teamId);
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

  const q = useTeamAnalytics(validTeam ? sport : '', teamId, { season, seasonType, window });
  // Same cache entry as the schedule section; used for the early header while analytics loads.
  const gamesQ = useTeamGames('nfl', teamId, null, validTeam);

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
  const allRows = useMemo(
    () => (data ? [...data.rows.offense, ...data.rows.defense, ...data.rows.charting] : []),
    [data],
  );
  const lookupRows = useMemo(() => [...allRows, ...(data?.tendencies?.rows ?? [])], [allRows, data]);
  const onHover = useCallback((key: string | null) => {
    if (!locked.current) setHighlightKey(key);
  }, []);
  const onSelect = useCallback(
    (key: string, lockOnly = false) => {
      if (locked.current === key) return lockOnly ? undefined : clear();
      locked.current = key;
      setHighlightKey(key);
      const r = lookupRows.find((x) => x.key === key);
      const t = data?.teams.find((x) => `team:${x.id}` === key);
      if (r) setAnnounce(`${r.label}: ${formatValue(r.value, r.format)}, ${rankLine(r.rank, r.rank_of, (r as TendencyRow).rank_order)}`);
      else if (t) setAnnounce(`${t.team.name}: offense rank ${t.off_rank ?? 'n/a'}, defense rank ${t.def_rank ?? 'n/a'}`);
    },
    [lookupRows, data, clear],
  );

  if (sport === 'nba') return <NbaTeamAnalytics teamId={teamId} />;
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

  if (data) {
    const pinned = (authed ? pinsQuery.data : undefined) ?? data.pinned_keys;
    const togglePin = (key: string) => {
      if (pinned.includes(key)) setPins.mutate(pinned.filter((k) => k !== key));
      else if (pinned.length < MAX_PINS) setPins.mutate([...pinned, key]);
    };
    const ctx: Ctx = {
      data,
      accent: pickAccent(data.team.color, data.team.alternate_color, theme),
      allRows,
      pinned,
      canPin: authed,
      togglePin,
      highlightKey,
      onHover,
      onSelect,
      window,
      seasonType,
      onWindow: (w) => setParam('w', w === 'season' ? null : w),
      onSeason: (s) => setParam('season', String(s)),
      onSeasonType: (t) => setParam('st', t === 'REG' ? null : t),
      pinError: setPins.isError,
      prsParam: parsePrs(params),
      covParam: parseCov(params),
      onCov: (id) => writeCov(params, setParams, id),
      csnParam: parseCsn(params),
      onCsn: (v) => writeCsn(params, setParams, v),
      zsnParam: parseZsn(params),
      onZsn: (year) => writeZsn(params, setParams, year),
      gsnParam: parseGsn(params),
      onGsn: (year) => writeGsn(params, setParams, year),
      sideParam: params.get('side'),
      grpParam: params.get('grp'),
      onTendencyParams: (side, grp) => setParams((prev) => {
        const next = new URLSearchParams(prev);
        if (side == null) next.delete('side'); else next.set('side', side);
        if (grp == null) next.delete('grp'); else next.set('grp', grp);
        return next;
      }, { replace: true }),
      announce: setAnnounce,
    };
    accent = ctx.accent;
    const all = buildSections(ctx);
    const wrap = (s: Section) => {
      const body = s.render();
      if (!body) return null;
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
    roster = rosterSection ? rosterSection.render() : null;
    analytics = all.filter((s) => s.id !== 'header' && s.id !== 'roster').map(wrap);
  }

  // One tree for the loading and loaded states: TeamGamesSections keeps its position, so the
  // analytics disclosure and keyboard focus survive analytics resolving. The log season is the URL
  // season, else the analytics default season; it shows loading until that is known, and falls
  // back to the server current season if analytics fails.
  return (
    <div
      className={data ? 'player-page ax-root' : 'player-page'}
      aria-busy={data ? q.isFetching : undefined}
      style={accent ? ({ '--ax-accent': accent } as CSSProperties) : undefined}
    >
      <button onClick={() => navigate(-1)} className="back-btn">
        ← Back
      </button>
      {header}
      <TeamGamesSections
        key="games"
        sport="nfl"
        teamId={teamId}
        logSeason={season ?? data?.season ?? null}
        logPending={season == null && !data && !q.isError}
        roster={roster}
        analytics={analytics}
      />
      <div className="ax-sr-only" aria-live="polite">
        {announce}
      </div>
    </div>
  );
}

interface Ctx {
  data: TeamPageData;
  accent: string;
  allRows: TeamRow[];
  pinned: string[];
  canPin: boolean;
  togglePin: (key: string) => void;
  highlightKey: string | null;
  onHover: (key: string | null) => void;
  onSelect: (key: string, lockOnly?: boolean) => void;
  window: WindowId;
  seasonType: SeasonType;
  onWindow: (w: WindowId) => void;
  onSeason: (s: number) => void;
  onSeasonType: (t: SeasonType) => void;
  pinError: boolean;
  prsParam: number | null;
  covParam: string;
  onCov: (id: string) => void;
  csnParam: number | 'total' | null;
  onCsn: (v: number | 'total') => void;
  zsnParam: number | null;
  onZsn: (season: number) => void;
  gsnParam: number | null;
  onGsn: (season: number) => void;
  sideParam: string | null;
  grpParam: string | null;
  onTendencyParams: (side: 'off' | 'def' | null, grp: string | null) => void;
  announce: (text: string) => void;
}

const usableRow = (r: TeamRow) => r.status === 'usable' && r.value != null;

function buildSections(c: Ctx): Section[] {
  const { data } = c;
  const usable = data.has_usable_data;
  const rows = c.allRows.filter(usableRow);
  const tendencyRows = data.tendencies?.rows ?? [];
  const tileRows = [...rows, ...tendencyRows.filter(usableRow)];
  const season = data.season;
  const subtitle = `NFL · ${season ?? ''} ${TYPE_LABEL[c.seasonType]}`.replace(/\s+/g, ' ');
  const tileKeys = [...new Set([...c.pinned, ...data.tile_keys])];
  const tiles = tileKeys
    .map((k) => tileRows.find((r) => r.key === k))
    .filter((r): r is TeamRow => !!r && r.delta != null)
    .slice(0, 4);
  const groups = [
    { id: 'offense', title: 'Offense', rows: data.rows.offense },
    { id: 'defense', title: 'Defense', rows: data.rows.defense },
    { id: 'charting', title: 'Charting', rows: data.rows.charting },
  ];
  const barRows = rows.filter((r) => r.z != null);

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
              windows={data.windows}
              window={c.window}
              onWindow={c.onWindow}
              seasons={data.seasons}
              season={season}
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
      render: () =>
        usable ? null : (
          <p className="ax-note">Team analytics are not available right now. Check back after the next game day.</p>
        ),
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
                sample={sampleLine(r.n, r.n_unit)}
                reference={
                  <AxChip delta={formatDelta(r.delta, r.format)} versus="league" rank={rankLine(r.rank, r.rank_of, (r as TendencyRow).rank_order) || undefined} />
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
        usable && rows.length > 0 ? (
          <>
            {data.takeaways.t4 ? <p className="ax-takeaway">{data.takeaways.t4}</p> : null}
            <AxMetricTable
              variant="team"
              groups={groups}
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
              return group.length ? <div key={kind}>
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
              </div> : null;
            })}
          </>
        ) : null,
    },
    {
      id: 'style',
      title: 'How they play',
      render: () => {
        const passRush = (side: 'offense' | 'defense', onSide: (s: 'offense' | 'defense') => void) => (
          <PassRushTeamSection teamId={String(data.team.id)} teamAbbr={data.team.abbr} side={side} onSide={onSide}
            seasonParam={c.prsParam}
            coverageParam={c.covParam} onCoverage={c.onCov} coverageSeason={c.csnParam} onCoverageSeason={c.onCsn} />
        );
        const fieldViews = (side: 'offense' | 'defense', onSide: (s: 'offense' | 'defense') => void) => (
          <FieldViewTeamSection teamId={String(data.team.id)} teamAbbr={data.team.abbr} side={side} onSide={onSide}
            zonesSeason={c.zsnParam} onZonesSeason={c.onZsn} gapsSeason={c.gsnParam} onGapsSeason={c.onGsn} />
        );
        if (!data.tendencies) {
          const side = c.sideParam === 'off' ? 'offense' : 'defense';
          const onSide = (s: 'offense' | 'defense') => c.onTendencyParams(s === 'offense' ? 'off' : 'def', c.grpParam);
          return <><div className="ax-pr">{passRush(side, onSide)}</div><div className="ax-pr">{fieldViews(side, onSide)}</div></>;
        }
        return (
          <AxTendencies block={data.tendencies} teamNick={data.team.name.split(' ').slice(-1)[0] ?? data.team.name}
            season={season} window={c.window} sideParam={c.sideParam} grpParam={c.grpParam}
            onParams={c.onTendencyParams} pinned={c.pinned} canPin={c.canPin} onTogglePin={c.togglePin}
            highlightKey={c.highlightKey} onHighlight={c.onHover} onSelect={c.onSelect} announce={c.announce}
            renderPassRush={({ side, onSide }) => passRush(side, onSide)}
            renderFieldViews={({ side, onSide }) => fieldViews(side, onSide)} />
        );
      },
    },
    {
      id: 'quadrant',
      title: 'Offense vs defense, all teams',
      render: () =>
        usable && data.teams.length > 0 ? (
          <>
            {data.takeaways.t5 ? <p className="ax-takeaway">{data.takeaways.t5}</p> : null}
            <AxQuadrant
              teams={data.teams}
              selectedId={data.team.id}
              highlightKey={c.highlightKey}
              onHover={c.onHover}
              onSelect={c.onSelect}
            />
          </>
        ) : null,
    },
    {
      id: 'rating-trajectory',
      title: null,
      render: () => <TeamRatingTrajectory teamAbbr={data.team.abbr} season={season} />,
    },
    {
      id: 'roster',
      title: 'Roster',
      render: () => <TeamRoster groups={data.roster} sport="nfl" />,
    },
    {
      id: 'attribution',
      title: null,
      render: () => (
        <>
          {data.season_only_note || data.tendencies?.season_only_note ? <p className="ax-note">{SEASON_ONLY}</p> : null}
          <AxAttribution ftn={data.attribution.ftn || tendencyRows.some((r) => r.source === 'ftn' && usableRow(r))} ngs={false} />
        </>
      ),
    },
  ];
}
