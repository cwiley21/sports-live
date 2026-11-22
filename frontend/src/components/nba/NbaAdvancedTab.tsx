import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentProps,
  type CSSProperties,
} from 'react';
import type { PlayerProfile } from '../../api/client';
import {
  filterAllowed,
  type MetricGroup,
  type MetricRow,
  type PlayerAdvanced,
  type SeasonType,
  type WindowId,
  type WindowOption,
} from '../../api/nbaAnalytics';
import { PIN_ERROR_MESSAGE, useNbaPins, useSetNbaPins } from '../../hooks/useNbaAnalytics';
import { useAppStore } from '../../store/appStore';
import { pickAccent } from '../../utils/teamColor';
import { useDataTheme } from '../TeamLogo';
import { AxChip } from '../analytics/AxChip';
import { AxFormChart } from '../analytics/AxFormChart';
import { AxLowerThird } from '../analytics/AxLowerThird';
import { AxMetricTable } from '../analytics/AxMetricTable';
import { AxNumeralStrip, AxNumeralTile } from '../analytics/AxNumeralTile';
import { AxPercentBar } from '../analytics/AxPercentBar';
import { MAX_PINS } from '../analytics/AxPinButton';
import { AxError, AxSkeleton } from '../analytics/AxStates';
import { AxWindowToggle } from '../analytics/AxWindowToggle';
import { formatDelta, formatValue, ordinal } from '../analytics/axFormat';
import { NbaAttribution } from './NbaAttribution';
import { NbaLineups } from './NbaLineups';
import { NbaShotProfile } from './NbaShotProfile';
import { cohortWord, lastName, nbaSampleLine, seasonLabelText, seasonOnlyNote, sourceLine } from './nbaFormat';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsNba.css';

// The shared Ax* components are typed against the NFL row shapes. These aliases read the shapes off
// the components themselves, so this file never imports the NFL API module.
type AxMetricRow = ComponentProps<typeof AxPercentBar>['row'];
type AxFormPoints = ComponentProps<typeof AxFormChart>['form'];
type AxWindowOptions = ComponentProps<typeof AxWindowToggle>['windows'];

const TYPE_LABEL: Record<SeasonType, string> = { REG: 'REG', POST: 'POST', BOTH: 'REG + POST' };
const GROUP_TITLE: Record<string, string> = { efficiency: 'Efficiency', onoff: 'On and off court' };
const FORM_CAPTION = 'Our calculation per game (v1). Season values in the table may come from stats.nba.com.';
const FORM_FALLBACK_LABEL = 'True shooting %';
const MIN_FORM_GAMES = 2;
const PINNABLE_GROUP = 'efficiency';
// The backend sends no windows when nothing was played; keep a way back from L5/L10.
const SEASON_WINDOW: AxWindowOptions = [{ id: 'season', text: 'Season', accessible: 'Season', selected: false }];

interface NbaAdvancedTabProps {
  profile: PlayerProfile;
  advanced: PlayerAdvanced | undefined;
  isLoading: boolean;
  isError: boolean;
  isFetching: boolean;
  onRetry: () => void;
  window: WindowId;
  onWindow: (w: WindowId) => void;
  season: number | null;
  onSeason: (s: number) => void;
  seasonType: SeasonType;
  onSeasonType: (t: SeasonType) => void;
}

const initials = (name: string) =>
  name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase();

const isUsable = (r: MetricRow) => r.status === 'usable' && r.value != null;

const toDirection = (d: string): AxMetricRow['direction'] =>
  d === 'higher_better' || d === 'lower_better' ? d : 'descriptive';

/** NBA row to the shape the shared table, bars and info popover expect (adds the NFL-only field). */
const toAxRow = (r: MetricRow): AxMetricRow => ({
  ...r,
  unit: r.unit || null,
  direction: toDirection(r.direction),
  coverage_text: null,
});

/** One source line per group: the single source of its shown rows, or both when they are mixed. */
function groupSourceLine(rows: MetricRow[]): string {
  const sources = new Set(rows.map((r) => r.source));
  const derived = rows.find((r) => r.source === 'derived');
  if (sources.size === 1) return sourceLine(rows[0].source, rows[0].calc_version);
  return `Source: stats.nba.com and our calculation (v${derived?.calc_version ?? 1}) from ESPN box scores.`;
}

export function NbaAdvancedTab(props: NbaAdvancedTabProps) {
  const { advanced, isLoading, isError, isFetching, onRetry } = props;
  const theme = useDataTheme();
  const authed = useAppStore((s) => s.authStatus === 'authenticated');
  const pinsQuery = useNbaPins('player');
  const setPins = useSetNbaPins('player');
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

  // Every row list passes the source allow-list again (T-14-70), then only usable rows are kept.
  const rows = useMemo(
    () => filterAllowed((advanced?.groups ?? []).flatMap((g) => filterAllowed(g.rows))).filter(isUsable),
    [advanced],
  );
  const byKey = useMemo(() => new Map(rows.map((r) => [r.key, r])), [rows]);

  const onHover = useCallback((key: string | null) => {
    if (locked.current) return;
    setHighlightKey(key);
  }, []);

  const onSelect = useCallback(
    (key: string) => {
      if (locked.current === key) return clear();
      locked.current = key;
      setHighlightKey(key);
      const r = byKey.get(key);
      if (r) {
        const pct = r.below_floor || r.percentile == null ? 'no percentile' : `${ordinal(r.percentile)} percentile`;
        setAnnounce(`${r.label}: ${formatValue(r.value, r.format)}, ${pct}`);
      }
    },
    [byKey, clear],
  );

  if (isLoading && !advanced) return <AxSkeleton label="Loading advanced stats" />;
  if (isError && !advanced) {
    return <AxError message="Could not load advanced stats. Check your connection and try again." onRetry={onRetry} />;
  }
  if (!advanced) return null;

  const pinned = (authed ? pinsQuery.data : undefined) ?? advanced.pinned_keys;
  const togglePin = (key: string) => {
    const next = pinned.includes(key)
      ? pinned.filter((k) => k !== key)
      : pinned.length < MAX_PINS
        ? [...pinned, key]
        : pinned;
    if (next !== pinned) setPins.mutate(next);
  };

  const team = advanced.player?.team;
  return (
    <NbaAdvancedBody
      {...props}
      advanced={advanced}
      accent={pickAccent(team?.color, team?.alternate_color, theme)}
      rows={rows}
      pinned={pinned}
      canPin={authed}
      onTogglePin={togglePin}
      pinError={setPins.isError}
      highlightKey={highlightKey}
      onHover={onHover}
      onSelect={onSelect}
      announce={announce}
      busy={isFetching}
    />
  );
}

interface BodyProps extends NbaAdvancedTabProps {
  advanced: PlayerAdvanced;
  accent: string;
  rows: MetricRow[];
  pinned: string[];
  canPin: boolean;
  onTogglePin: (key: string) => void;
  pinError: boolean;
  highlightKey: string | null;
  onHover: (key: string | null) => void;
  onSelect: (key: string) => void;
  announce: string;
  busy: boolean;
}

function NbaAdvancedBody(p: BodyProps) {
  const { advanced, profile, rows, pinned } = p;
  const position = advanced.player?.position_group ?? advanced.player?.position ?? profile.position_abbr;
  const guard = cohortWord(position);
  const seasonText = seasonLabelText(advanced.season_label, advanced.season ?? p.season);
  const axRows = useMemo(() => rows.map(toAxRow), [rows]);

  // Pinned stats lead the tiles; the API's tile_keys fill the rest, never padded. A tile needs a
  // same-source position reference, so rows without one are skipped.
  const tileKeys = [...new Set([...pinned, ...advanced.tile_keys])];
  const tiles = tileKeys
    .map((k) => rows.find((r) => r.key === k))
    .filter((r): r is MetricRow => !!r && r.peer_avg != null)
    .slice(0, 4);
  const barRows = axRows.filter((r) => r.group === PINNABLE_GROUP && !r.below_floor && r.percentile != null);
  const nothing = rows.length === 0;
  const note = seasonOnlyNote(advanced.season_only_groups);
  const windowText = advanced.windows.find((w) => w.id === p.window)?.accessible;
  const live = p.announce || (windowText && !p.busy ? `Showing ${windowText}, ${seasonText}` : '');

  return (
    <div
      className="ax-root axn-root"
      aria-busy={p.busy}
      style={{ '--ax-accent': p.accent } as CSSProperties}
    >
      <NbaAdvancedHeader {...p} position={position} seasonText={seasonText} />
      {nothing ? (
        // Empty selection: the header controls above stay, so the user can switch back.
        <>
          <p className="ax-note ax-empty" role="status">
            No advanced stats for this season, season type and window. Pick another option above.
          </p>
          {note ? <p className="ax-note">{note}</p> : null}
        </>
      ) : (
        <>
          <AxNumeralStrip hasTiles={tiles.length > 0}>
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
                    delta={formatDelta((r.value ?? 0) - (r.peer_avg ?? 0), r.format)}
                    versus={`${guard} avg`}
                    rank={r.rank != null && r.rank_of != null ? `${ordinal(r.rank)} of ${r.rank_of}` : undefined}
                  />
                }
              />
            ))}
          </AxNumeralStrip>
          <NbaAdvancedVisuals {...p} position={position} axRows={axRows} barRows={barRows} guard={guard} seasonText={seasonText} note={note} />
        </>
      )}
      <NbaAttribution
        nbaStats={advanced.attribution.nba_stats}
        derivedVersion={advanced.attribution.derived_calc_version}
      />
      <div className="ax-sr-only" aria-live="polite">
        {live}
      </div>
    </div>
  );
}

interface HeaderProps extends BodyProps {
  position: string | null | undefined;
  seasonText: string;
}

function NbaAdvancedHeader(p: HeaderProps) {
  const { advanced, profile } = p;
  const season = advanced.season ?? p.season;
  const sub = [
    'NBA',
    advanced.player?.position ?? profile.position_abbr ?? '',
    `${p.seasonText} ${TYPE_LABEL[p.seasonType]}`.trim(),
  ]
    .filter(Boolean)
    .join(' · ');
  const windows: WindowOption[] = advanced.windows;
  return (
    <AxLowerThird
      as="h2"
      accent={p.accent}
      title={profile.name}
      subtitle={sub}
      media={
        profile.headshot_url ? (
          <img className="player-headshot" src={profile.headshot_url} alt="" width={40} height={40} />
        ) : (
          <span className="player-headshot player-headshot-fallback" aria-hidden="true">
            {initials(profile.name)}
          </span>
        )
      }
      controls={
        <AxWindowToggle
          windows={
            windows.length > 0 || p.window === 'season'
              ? windows.map((w) => ({ ...w, selected: w.selected ?? false }))
              : SEASON_WINDOW
          }
          window={p.window}
          onWindow={p.onWindow}
          seasons={advanced.seasons}
          season={season}
          onSeason={p.onSeason}
          seasonType={p.seasonType}
          onSeasonType={p.onSeasonType}
        />
      }
    />
  );
}

interface VisualsProps extends HeaderProps {
  axRows: AxMetricRow[];
  barRows: AxMetricRow[];
  guard: string;
  note: string;
}

function NbaAdvancedVisuals(p: VisualsProps) {
  const { advanced, highlightKey, profile } = p;

  // Efficiency rows can be pinned; the on/off group is not pinnable server-side, so it sits in its
  // own table without pin controls.
  const toTable = (g: MetricGroup) => {
    const shown = filterAllowed(g.rows).filter(isUsable);
    return {
      id: g.key,
      title: `${GROUP_TITLE[g.key] ?? g.label} · ${groupSourceLine(shown)}`,
      rows: shown.map(toAxRow),
      pinnable: g.key === PINNABLE_GROUP,
    };
  };
  const tables = advanced.groups.map(toTable).filter((t) => t.rows.length > 0);
  const pinnableTables = tables.filter((t) => t.pinnable);
  const otherTables = tables.filter((t) => !t.pinnable);

  const form = advanced.form;
  const formPoints: AxFormPoints = (form?.points ?? []).map((pt) => ({ ...pt, in_window: pt.in_window ?? true }));
  const formGames = formPoints.filter((pt) => pt.value != null).length;
  const showForm = !!form && form.source === 'derived' && formGames >= MIN_FORM_GAMES;
  const band = form?.league_band;
  const formBand =
    band && band.p25 != null && band.p75 != null && band.mean != null
      ? { p25: band.p25, p75: band.p75, mean: band.mean }
      : null;
  const formRow = form ? p.axRows.find((r) => r.key === form.key) : undefined;
  const windowSize = advanced.window === 'l5' ? 5 : advanced.window === 'l10' ? 10 : null;
  const formCaption = FORM_CAPTION.replace('(v1)', `(v${form?.calc_version ?? 1})`);

  return (
    <>
      {pinnableTables.length > 0 ? (
        <AxMetricTable
          variant="player"
          groups={pinnableTables.map(({ id, title, rows }) => ({ id, title, rows }))}
          highlightKey={highlightKey}
          onHighlight={p.onHover}
          onSelect={p.onSelect}
          pinned={p.pinned}
          canPin={p.canPin}
          onTogglePin={p.onTogglePin}
        />
      ) : null}
      {p.pinError ? <p className="ax-note" role="alert">{PIN_ERROR_MESSAGE}</p> : null}
      {otherTables.length > 0 ? (
        <AxMetricTable
          variant="player"
          groups={otherTables.map(({ id, title, rows }) => ({ id, title, rows }))}
          highlightKey={highlightKey}
          onHighlight={p.onHover}
          onSelect={p.onSelect}
        />
      ) : null}
      {p.barRows.length > 0 ? (
        <section className="ax-section">
          {advanced.takeaways.t1 ? <p className="ax-takeaway">{advanced.takeaways.t1}</p> : null}
          {p.barRows.map((r) => (
            <AxPercentBar
              key={r.key}
              row={r}
              metricKey={r.key}
              highlighted={highlightKey === r.key}
              onHover={p.onHover}
              onSelect={p.onSelect}
            />
          ))}
        </section>
      ) : null}
      <NbaShotProfile
        shots={advanced.shots}
        entity="player"
        name={profile.name}
        season={p.seasonText}
        accent={p.accent}
        takeaway={advanced.takeaways.ts1}
        espnId={profile.espn_id}
        seasonYear={advanced.season}
        seasonType={advanced.season_type}
      />
      {showForm && form ? (
        <section className="ax-section">
          <h2 className="ax-section__title">Game by game</h2>
          {advanced.takeaways.t3 ? <p className="ax-takeaway">{advanced.takeaways.t3}</p> : null}
          <AxFormChart
            form={formPoints}
            band={formBand}
            windowSize={windowSize}
            accentColor={p.accent}
            summaryLabel={`${formRow?.label ?? FORM_FALLBACK_LABEL} by game`}
            metricKey={form.key}
            highlightKey={highlightKey}
            onHover={p.onHover}
            onSelect={p.onSelect}
          />
          <p className="ax-note">{formCaption}</p>
        </section>
      ) : null}
      <NbaLineups lineups={advanced.lineups} title={`Lineups with ${lastName(profile.name)}`} />
      {p.note ? <p className="ax-note">{p.note}</p> : null}
    </>
  );
}
