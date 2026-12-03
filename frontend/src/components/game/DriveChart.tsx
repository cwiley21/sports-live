import { useContext, useEffect, useId, useState, type KeyboardEvent } from 'react';
import './DriveChart.css';
import { FieldProjectionContext, FootballField, sanitizeId, END_ZONE_YD, type FieldViewport } from '../../viz';
import { useGameDrives } from '../../hooks/useNflSpatial';
import type { DrivePlay } from '../../api/nflAnalytics';
import { AxSkeleton } from '../analytics/AxStates';
import { FieldViewCard } from '../analytics/fieldViews/FieldViewCard';
import { FieldViewStateNotice } from '../analytics/fieldViews/FieldViewStates';
import { driveRows, type DriveRowView } from '../analytics/fieldViews/fieldViewModel';

// Strip geometry: full 120 yd length, cropped to +/- 6 yd around the field center so the strip is short.
// Padding 10 gives a 1220 unit wide viewBox, rendered at 312 CSS px (0.2557 px per unit, 2.557 px per yd).
const PAD = 10;
const VIEWBOX_W = 1200 + 2 * PAD;
const PX_PER_UNIT = 312 / VIEWBOX_W;
const PX_PER_YD = PX_PER_UNIT * 10;
const unitsForPx = (px: number) => px / PX_PER_UNIT;
const LABEL_SIZE = Math.round(unitsForPx(11) * 100) / 100;
const VIEWPORT: FieldViewport = { kind: 'local', losY: 60, aheadYd: 60, behindYd: 60, lateralYd: 6 };
const CENTER_X = 160 / 3 / 2;
const BAR_PX = 16;
const BAR_HALF_YD = BAR_PX / PX_PER_YD / 2;
const SEG_PX = 8;
const SEG_HALF_YD = SEG_PX / PX_PER_YD / 2;
const MIN_PX = 3;

/** yardline_100 (distance to the opponent end zone) to field length coordinate; own end zone at the left. */
const worldY = (yardline100: number) => END_ZONE_YD + (100 - yardline100);

function spot(yardline100: number): string {
  const own = 100 - yardline100;
  if (own === 50) return 'midfield';
  return own < 50 ? `own ${own}` : `the opponent's ${yardline100}`;
}

const ordinal = (n: number) => `${n}${['th', 'st', 'nd', 'rd'][n % 100 > 10 && n % 100 < 14 ? 0 : Math.min(n % 10, 4) % 4] ?? 'th'}`;

type PlayKind = 'pass' | 'run' | 'penalty';
function playKind(p: DrivePlay): PlayKind {
  if (p.is_penalty) return 'penalty';
  return /pass|sack|incomplete/i.test(p.play_type) ? 'pass' : 'run';
}

/** Draws a rectangle between two field positions, using the enclosing field projection. */
function Span({
  from,
  to,
  halfYd,
  className,
  dataKind,
  children,
}: {
  from: number;
  to: number;
  halfYd: number;
  className: string;
  dataKind?: string;
  children?: (box: { cx: number; cy: number }) => React.ReactNode;
}) {
  const proj = useContext(FieldProjectionContext);
  if (!proj) return null;
  const a = proj.project(CENTER_X - halfYd, Math.min(from, to));
  const b = proj.project(CENTER_X + halfYd, Math.max(from, to));
  const x = Math.min(a.px, b.px);
  const y = Math.min(a.py, b.py);
  const w = Math.max(Math.abs(b.px - a.px), unitsForPx(MIN_PX));
  const h = Math.abs(b.py - a.py);
  return (
    <g className={className} data-kind={dataKind}>
      <rect x={x} y={y} width={w} height={h} rx={unitsForPx(2)} />
      {children?.({ cx: x + w / 2, cy: y + h / 2 })}
    </g>
  );
}

/** One-line drive sentence: shown as the strip's visible summary and used as its description. */
function driveSentence(row: DriveRowView): string {
  const { drive, result } = row;
  const desc = [
    `Drive ${row.n}, ${drive.team ?? 'team unknown'}${drive.start_qtr != null ? `, Q${drive.start_qtr}` : ''}: started at ${spot(row.startYd!)}, ended at ${spot(row.endYd!)}.`,
    result.detail ?? result.word,
  ].join(' ');
  return `${desc}.`;
}

function DriveStrip({ row, summaryId }: { row: DriveRowView; summaryId: string }) {
  const { result } = row;
  return (
    <FootballField
      title={`Drive ${row.n}`}
      description={driveSentence(row)}
      summaryId={summaryId}
      viewport={VIEWPORT}
      orientation="landscape"
      padding={PAD}
      labelSize={LABEL_SIZE}
      showNumbers
    >
      <Span
        from={worldY(row.startYd!)}
        to={worldY(row.endYd!)}
        halfYd={BAR_HALF_YD}
        className={`dc-bar dc-bar--${result.kind}`}
        dataKind={result.kind}
      >
        {({ cx, cy }) => (
          <text className="dc-glyph" x={cx} y={cy} dominantBaseline="central" textAnchor="middle">
            {result.glyph}
          </text>
        )}
      </Span>
    </FootballField>
  );
}

function playLine(p: DrivePlay): string {
  const down = p.down != null ? `${ordinal(p.down)} & ${p.distance ?? '-'}` : 'No down';
  const yards = p.yards == null ? 'no yardage' : `${p.yards > 0 ? '+' : ''}${p.yards} yds`;
  const tags = [p.scoring_play ? 'Score' : null, p.is_turnover ? 'Turnover' : null, p.is_penalty ? 'Penalty' : null].filter(
    (t): t is string => t != null,
  );
  return [down, p.play_type, yards, ...tags].join(' · ');
}

function PlayDetail({ row, id }: { row: DriveRowView; id: string }) {
  const plays = row.drive.plays;
  const drawable = plays.filter((p) => p.start_yardline_100 != null && p.yards != null);
  return (
    <div className="dc-detail" id={id}>
      {drawable.length > 0 && (
        <FootballField
          title={`Plays in drive ${row.n}`}
          description={`${plays.length} plays: passes solid white, runs outlined, penalties outlined in red.`}
          viewport={VIEWPORT}
          orientation="landscape"
          padding={PAD}
          labelSize={LABEL_SIZE}
          showNumbers
        >
          {drawable.map((p, i) => (
            <Span
              key={p.seq ?? i}
              from={worldY(p.start_yardline_100!)}
              to={worldY(p.start_yardline_100! - p.yards!)}
              halfYd={SEG_HALF_YD}
              className={`dc-seg dc-seg--${playKind(p)}`}
              dataKind={playKind(p)}
            />
          ))}
        </FootballField>
      )}
      {plays.length === 0 ? (
        <p className="dc-note">No plays recorded for this drive.</p>
      ) : (
        <ol className="dc-plays">
          {plays.map((p, i) => (
            <li key={p.seq ?? i}>{playLine(p)}</li>
          ))}
        </ol>
      )}
      <p className="dc-note">
        {row.result.detail ?? row.result.word}
        {row.drive.yards != null ? ` · ${row.drive.yards} yds` : ''}
      </p>
    </div>
  );
}

interface Props {
  gameId: string;
  isLive: boolean;
  awayAbbr?: string | null;
  homeAbbr?: string | null;
  scoreLine?: string | null;
}

export function DriveChart({ gameId, isLive, awayAbbr, homeAbbr, scoreLine }: Props) {
  const q = useGameDrives(gameId, isLive);
  // The open row is remembered with its game, so a different game never shows an old row open.
  const [open, setOpen] = useState<{ gameId: string; id: number } | null>(null);
  const idBase = sanitizeId(useId());
  const openId = open && open.gameId === gameId ? open.id : null;

  useEffect(() => {
    if (openId == null) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(null);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [openId]);

  const resp = q.data;
  if (!resp) {
    if (q.isError) return <FieldViewStateNotice state={{ kind: 'error' }} noun="drives" onRetry={() => void q.refetch()} />;
    return (
      <div className="fv-frame">
        <AxSkeleton label="Loading drives" />
      </div>
    );
  }
  if (resp.drives.length === 0) {
    return (
      <div className="dc-block">
        <h4 className="dc-empty-title">{resp.live || isLive ? 'No drives yet.' : 'No drive data for this game.'}</h4>
        {(resp.live || isLive) && <p className="dc-note">Drives appear as the game is played.</p>}
      </div>
    );
  }

  const view = driveRows(resp);
  const other = view.rows.filter((r) => r.lane == null);
  const toggle = (n: number) => setOpen(openId === n ? null : { gameId, id: n });
  const onKeyDown = (n: number) => (e: KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      toggle(n);
    }
  };

  const renderRow = (r: DriveRowView) => {
    if (!r.charted) {
      return (
        <li key={r.n} className="dc-row dc-row--text">
          {r.text}
        </li>
      );
    }
    const isOpen = openId === r.n;
    const detailId = `dc-detail-${gameId}-${r.n}`;
    const summaryId = `${idBase}-drive-${r.n}-summary`;
    return (
      <li key={r.n} className="dc-row">
        <button
          type="button"
          className="dc-row-btn viz-selectable"
          aria-expanded={isOpen}
          aria-controls={isOpen ? detailId : undefined}
          onClick={() => toggle(r.n)}
          onKeyDown={onKeyDown(r.n)}
        >
          <span className="dc-row-label">{r.label || `Drive ${r.n}`}</span>
          <span className="dc-strip">
            <DriveStrip row={r} summaryId={summaryId} />
          </span>
          <span className="dc-result">
            <span className="dc-result-glyph">{r.result.glyph}</span> {r.result.detail ?? r.result.word}
          </span>
        </button>
        <p className="viz-comparison-caption" id={summaryId}>
          {driveSentence(r)}
        </p>
        {isOpen && <PlayDetail row={r} id={detailId} />}
      </li>
    );
  };

  const lane = (title: string, rows: DriveRowView[]) =>
    rows.length === 0 ? null : (
      <section className="dc-lane" aria-label={`${title} drives`}>
        <h4 className="dc-lane-title">{title}</h4>
        <ul className="dc-rows">{rows.map(renderRow)}</ul>
      </section>
    );

  return (
    <FieldViewCard
      title="Drives"
      subtitle="One bar per drive, from its starting yard line to where it ended. Tap a drive for its plays."
      footer={
        resp.live && !resp.live_verified ? (
          <p className="dc-note dc-caveat">
            Live drives come from ESPN play-by-play and are not yet checked against a live game.
          </p>
        ) : undefined
      }
    >
      <div className="dc-block">
        <div className="dc-head">
          <span className="dc-count">{`${view.rows.length} drives`}</span>
          {scoreLine ? <span className="dc-score">{scoreLine}</span> : null}
          {resp.live && <span className="gd-chip dc-live">Live</span>}
        </div>
        {lane(awayAbbr ?? resp.teams.away ?? 'Away', view.away)}
        {lane(homeAbbr ?? resp.teams.home ?? 'Home', view.home)}
        {lane('Other', other)}
      </div>
    </FieldViewCard>
  );
}
