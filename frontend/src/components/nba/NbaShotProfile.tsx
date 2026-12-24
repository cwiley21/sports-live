import { useId, useState } from 'react';
import type { SeasonType, ShotsBlock } from '../../api/nbaAnalytics';
import { useNbaShots } from '../../hooks/useNbaAnalytics';
import { formatDelta, formatValue } from '../analytics/axFormat';
import { MAX_DRAWN_POINTS, bestShotZone, sanitizeId, totalAttempts } from '../../viz';
import { nbaSampleLine, shotSourceLine } from './nbaFormat';
import { NbaShotChart } from './NbaShotChart';
import type { ShotView } from '../../viz';
import '../../styles/Analytics.css';
import '../../styles/AnalyticsNba.css';


// UI-SPEC: above MAX_DRAWN_POINTS attempts the Makes and misses toggle is not rendered (performance guard).
interface NbaShotProfileProps {
  /** `shots` from the player or team payload; null (or any status but usable) renders nothing at all. */
  shots: ShotsBlock | null | undefined;
  entity: 'player' | 'team';
  /** Player or team name, used in the chart's accessible label. */
  name: string;
  /** Season text such as 2025-26. */
  season: string;
  accent?: string | null;
  /** TS1 line from the API (`takeaways.TS1`). A player-page fallback is built when it is missing. */
  takeaway?: string | null;
  /** Player only: ESPN id for the lazy makes-and-misses request. */
  espnId?: string;
  /** Player only: season year and season type the zones were computed for (same values as the query). */
  seasonYear?: number | null;
  seasonType?: SeasonType;
}

export function NbaShotProfile({
  shots,
  entity,
  name,
  season,
  accent,
  takeaway,
  espnId,
  seasonYear,
  seasonType,
}: NbaShotProfileProps) {
  const titleId = useId();
  const takeawayId = `${sanitizeId(useId())}-takeaway`;
  const [view, setView] = useState<ShotView>('zones');
  // Latches true the first time Makes and misses is chosen; the points request waits for it.
  const [pointsRequested, setPointsRequested] = useState(false);
  const [highlight, setHighlight] = useState<string | null>(null);

  const hasZones = !!shots && shots.zones.some((z) => z.fga >= 1);
  const usable = !!shots && shots.status === 'usable' && hasZones;
  const canToggle =
    usable &&
    entity === 'player' &&
    !!espnId &&
    shots.points_available &&
    totalAttempts(shots.zones) <= MAX_DRAWN_POINTS;

  // Always called (hooks cannot be conditional); `enabled` keeps it idle until the view is selected.
  const pointsQuery = useNbaShots('nba', espnId, { season: seasonYear, seasonType }, canToggle && pointsRequested);

  if (!usable) return null;

  const pointsFailed = pointsQuery.isError;
  // The server answers 422 when the raw attempt count is over the cap. Only Hex reacts to it (hidden, no text).
  const errStatus = (pointsQuery.error as { response?: { status?: number } } | null | undefined)?.response?.status;
  const hexOverCap = pointsFailed && errStatus === 422;
  const shownView: ShotView =
    canToggle && !pointsFailed && (view === 'points' || (view === 'hex' && !hexOverCap)) ? view : 'zones';
  const loadingPoints = shownView === 'points' && pointsQuery.isPending;
  const loadingHex = shownView === 'hex' && pointsQuery.isPending;
  const hexFailed = view === 'hex' && pointsFailed && !hexOverCap;

  const choose = (next: ShotView) => {
    setView(next);
    setHighlight(null);
    if (next === 'points' || next === 'hex') {
      setPointsRequested(true);
      if (pointsQuery.isError) void pointsQuery.refetch();
    }
  };

  let line = takeaway ?? '';
  if (!line && entity === 'player') {
    const best = bestShotZone(shots.zones);
    if (best) {
      const gap = best.delta != null ? ` (${formatDelta(best.delta, 'rate')} vs league)` : '';
      line = `Best shooting zone: ${best.zone}, ${formatValue(best.pct, 'rate')}${gap}.`;
    }
  }

  const announce = pointsRequested
    ? shownView === 'points'
      ? 'Showing makes and misses'
      : shownView === 'hex'
        ? 'Showing shot hexes'
        : 'Showing zones'
    : '';

  return (
    <section
      className="ax-section axn-zones"
      aria-labelledby={titleId}
      aria-describedby={line ? takeawayId : undefined}
      onKeyDown={(e) => {
        // Escape clears the cross-highlight whether it came from a table row or bubbled up from the chart.
        if (e.key === 'Escape') setHighlight(null);
      }}
    >
      <h2 className="ax-section__title" id={titleId}>
        Shot profile
      </h2>
      <p className="axn-section-source">{shotSourceLine(shots.source)}</p>
      {line ? (
        <p className="ax-takeaway" id={takeawayId}>
          {line}
        </p>
      ) : null}

      <div className="ax-table-wrap">
        <p className="ax-note ax-swipe">Swipe sideways to see all columns.</p>
        <table className="ax-table axn-zones__table">
          <caption className="ax-sr-only">{`Shooting by zone, ${name}, ${season}`}</caption>
          <thead>
            <tr>
              <th scope="col">Zone</th>
              <th scope="col">FG%</th>
              <th scope="col">League</th>
              <th scope="col">vs league</th>
              <th scope="col">Shots</th>
            </tr>
          </thead>
          <tbody>
            {shots.zones.map((z) => (
              <tr
                key={z.zone}
                tabIndex={0}
                className={highlight === z.zone ? 'is-highlighted' : undefined}
                onMouseEnter={() => setHighlight(z.zone)}
                onMouseLeave={() => setHighlight(null)}
                onFocus={() => setHighlight(z.zone)}
                onBlur={() => setHighlight(null)}
              >
                <th scope="row">{z.zone}</th>
                <td className="ax-td--value">{formatValue(z.pct, 'rate')}</td>
                <td>{formatValue(z.league_pct, 'rate')}</td>
                <td>{formatDelta(z.delta, 'rate')}</td>
                <td>{nbaSampleLine(z.fga, 'shots')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {canToggle ? (
        <div className="axn-zones__controls">
          <div className="ax-toggle" role="group" aria-label="Shot view">
            <button
              type="button"
              className="ax-toggle__btn"
              aria-pressed={shownView === 'zones'}
              onClick={() => choose('zones')}
            >
              Zones
            </button>
            <button
              type="button"
              className="ax-toggle__btn"
              aria-pressed={shownView === 'points'}
              onClick={() => choose('points')}
            >
              Makes and misses
            </button>
            {hexOverCap ? null : (
              <button
                type="button"
                className="ax-toggle__btn"
                aria-pressed={shownView === 'hex'}
                onClick={() => choose('hex')}
              >
                Hex
              </button>
            )}
          </div>
          {loadingHex ? (
            <p className="axn-toggle-note" role="status">
              Loading shot hexes
            </p>
          ) : null}
          {hexFailed ? (
            <p className="axn-toggle-note" role="status">
              Could not load the hex view. Check your connection and try again.
            </p>
          ) : null}
          {loadingPoints ? (
            <p className="axn-toggle-note" role="status">
              Loading makes and misses
            </p>
          ) : null}
          {pointsFailed && view === 'points' ? (
            <p className="axn-toggle-note" role="status">
              Could not load makes and misses. Check your connection and try again.
            </p>
          ) : null}
          <span className="ax-sr-only" aria-live="polite">
            {announce}
          </span>
        </div>
      ) : null}

      <div className="axn-zones__chart">
        <NbaShotChart
          zones={shots.zones}
          points={shownView === 'points' || shownView === 'hex' ? pointsQuery.data?.points : undefined}
          view={shownView}
          accent={accent}
          highlightKey={highlight}
          onHighlight={setHighlight}
          name={name}
          season={season}
        />
      </div>
    </section>
  );
}
