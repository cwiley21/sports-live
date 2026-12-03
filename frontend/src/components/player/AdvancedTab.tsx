import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import type { PlayerProfile } from '../../api/client';
import type { MetricRow, PlayerAdvanced, SeasonType, WindowId, WindowOption } from '../../api/nflAnalytics';
import { PIN_ERROR_MESSAGE, usePins, useSetPins } from '../../hooks/useNflAnalytics';
import { useAppStore } from '../../store/appStore';
import { pickAccent } from '../../utils/teamColor';
import { useDataTheme } from '../TeamLogo';
import { AxAttribution } from '../analytics/AxAttribution';
import { AxChip } from '../analytics/AxChip';
import { AxFormChart } from '../analytics/AxFormChart';
import { AxLowerThird } from '../analytics/AxLowerThird';
import { AxMetricTable } from '../analytics/AxMetricTable';
import { AxNumeralStrip, AxNumeralTile } from '../analytics/AxNumeralTile';
import { AxPercentBar } from '../analytics/AxPercentBar';
import { AxError, AxSkeleton } from '../analytics/AxStates';
import { MAX_PINS } from '../analytics/AxPinButton';
import { AxWindowToggle } from '../analytics/AxWindowToggle';
import { FieldViewSection, useFieldViewAvailable } from './FieldViewSection';
import { formatDelta, formatValue, ordinal, sampleLine } from '../analytics/axFormat';
import '../../styles/Analytics.css';

const TYPE_LABEL: Record<SeasonType, string> = { REG: 'Regular season', POST: 'Postseason', BOTH: 'Both' };
const SEASON_ONLY = 'Share, WOPR and Next Gen Stats metrics are season-only.';
// The backend sends no windows when nothing was played; keep a way back from L5/L10.
const SEASON_WINDOW: WindowOption[] = [{ id: 'season', text: 'Season', accessible: 'Season', selected: false }];

interface AdvancedTabProps {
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

/**
 * The Field view sits beside the advanced metric groups, not inside them, so it stays visible
 * while those are loading, errored or empty. Its Escape handling (zone cells) only acts on a
 * selected cell, and the metric Escape listener only clears the metric highlight.
 */
export function AdvancedTab(props: AdvancedTabProps) {
  const { profile } = props;
  const fieldAvailable = useFieldViewAvailable(profile.espn_id, profile.position_abbr);
  return (
    <>
      <AdvancedMetrics {...props} />
      {fieldAvailable ? (
        <div className="ax-root">
          <FieldViewSection espnId={profile.espn_id} positionAbbr={profile.position_abbr} subjectName={profile.name} />
        </div>
      ) : null}
    </>
  );
}

function AdvancedMetrics(props: AdvancedTabProps) {
  const { advanced, isLoading, isError, isFetching, onRetry } = props;
  const theme = useDataTheme();
  const authed = useAppStore((s) => s.authStatus === 'authenticated');
  const pinsQuery = usePins('player');
  const setPins = useSetPins('player');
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

  const rows = useMemo(
    () => (advanced?.groups ?? []).flatMap((g) => g.rows).filter(isUsable),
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

  return (
    <AdvancedBody
      {...props}
      advanced={advanced}
      accent={pickAccent(null, null, theme)}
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

interface BodyProps extends AdvancedTabProps {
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

function AdvancedBody(p: BodyProps) {
  const { advanced, profile, rows, pinned } = p;
  const peer = profile.position_abbr ?? 'position';
  // Pinned stats lead the tiles; tile_keys fill the rest, never padded.
  const tileKeys = [...new Set([...pinned, ...advanced.tile_keys])];
  const tiles = tileKeys
    .map((k) => rows.find((r) => r.key === k))
    .filter((r): r is MetricRow => !!r && r.peer_avg != null)
    .slice(0, 4);
  const isVolume = (r: MetricRow) => r.group === 'volume';
  const barRows = rows.filter(
    (r) => !r.below_floor && r.percentile != null && (!isVolume(r) || pinned.includes(r.key)),
  );
  const volumeBars = rows.filter(
    (r) => isVolume(r) && !pinned.includes(r.key) && !r.below_floor && r.percentile != null,
  );
  const formRow = advanced.form ? rows.find((r) => r.key === advanced.form!.key) : undefined;
  const windowSize = advanced.window === 'l5' ? 5 : advanced.window === 'l10' ? 10 : null;
  const nothing = rows.length === 0;

  return (
    <div className="ax-root" aria-busy={p.busy} style={{ '--ax-accent': p.accent } as CSSProperties}>
      <AdvancedHeader {...p} peer={peer} />
      {nothing ? (
        // Empty selection: the header controls above stay, so the user can switch back.
        <>
          <p className="ax-note ax-empty" role="status">
            No advanced stats for this season, season type and window. Pick another option above.
          </p>
          {advanced.season_only_note ? <p className="ax-note">{SEASON_ONLY}</p> : null}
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
                sample={sampleLine(r.n, r.n_unit)}
                reference={
                  <AxChip
                    delta={formatDelta((r.value ?? 0) - (r.peer_avg ?? 0), r.format)}
                    versus={`${peer} avg`}
                    rank={r.rank != null && r.rank_of != null ? `${ordinal(r.rank)} of ${r.rank_of}` : undefined}
                  />
                }
              />
            ))}
          </AxNumeralStrip>
          <AdvancedVisuals {...p} barRows={barRows} volumeBars={volumeBars} formRow={formRow} windowSize={windowSize} peer={peer} />
        </>
      )}
      <AxAttribution ftn={false} ngs={advanced.attribution.ngs} />
      <div className="ax-sr-only" aria-live="polite">
        {p.announce}
      </div>
    </div>
  );
}

interface HeaderProps extends BodyProps {
  peer: string;
}

function AdvancedHeader(p: HeaderProps) {
  const { advanced, profile } = p;
  const season = advanced.season ?? p.season;
  const sub = `NFL · ${advanced.player?.position ?? profile.position_abbr ?? ''} · ${season ?? ''} ${TYPE_LABEL[p.seasonType]}`
    .replace(/\s+/g, ' ')
    .replace('·  ·', '·');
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
          windows={advanced.windows.length > 0 || p.window === 'season' ? advanced.windows : SEASON_WINDOW}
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
  barRows: MetricRow[];
  volumeBars: MetricRow[];
  formRow: MetricRow | undefined;
  windowSize: number | null;
}

function AdvancedVisuals(p: VisualsProps) {
  const { advanced, highlightKey } = p;
  const form = advanced.form;
  return (
    <>
      <AxMetricTable
        variant="player"
        groups={advanced.groups}
        peerLabel={p.peer}
        highlightKey={highlightKey}
        onHighlight={p.onHover}
        onSelect={p.onSelect}
        pinned={p.pinned}
        canPin={p.canPin}
        onTogglePin={p.onTogglePin}
      />
      {p.pinError ? <p className="ax-note" role="alert">{PIN_ERROR_MESSAGE}</p> : null}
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
      {p.volumeBars.length > 0 ? (
        <details className="ax-volume">
          <summary>{`Volume per game (${p.volumeBars.length} bars)`}</summary>
          {advanced.volume_takeaway ? <p className="ax-takeaway">{advanced.volume_takeaway}</p> : null}
          {p.volumeBars.map((r) => (
            <AxPercentBar
              key={r.key}
              row={r}
              metricKey={r.key}
              highlighted={highlightKey === r.key}
              onHover={p.onHover}
              onSelect={p.onSelect}
            />
          ))}
        </details>
      ) : null}
      {form && p.formRow && form.points.some((pt) => pt.value != null) ? (
        <section className="ax-section">
          {advanced.takeaways.t3 ? <p className="ax-takeaway">{advanced.takeaways.t3}</p> : null}
          <AxFormChart
            form={form.points}
            band={form.league_band}
            windowSize={p.windowSize}
            accentColor={p.accent}
            summaryLabel={`${p.formRow.label} by game`}
            metricKey={form.key}
            highlightKey={highlightKey}
            onHover={p.onHover}
            onSelect={p.onSelect}
          />
        </section>
      ) : null}
      {advanced.season_only_note ? <p className="ax-note">{SEASON_ONLY}</p> : null}
    </>
  );
}
