import { useId, type ReactNode } from 'react';
import '../../../styles/Analytics.css';
import './fieldViews.css';
import {
  Annotation,
  FootballField,
  PlotTooltip,
  Polygon,
  THROW_ZONE_VIEWPORT,
  panelLabelSize,
  sanitizeId,
  smallSampleLine,
  summarizeRate,
  usePlotSelection,
  zoneRect,
  type PlotSelection,
} from '../../../viz';
import type { Attribution } from '../../../api/nflAnalytics';
import { AxAttribution } from '../AxAttribution';
import { FieldViewStateNotice } from './FieldViewStates';
import { FieldViewCard } from './FieldViewCard';
import { DASH, formatPts, type ThrowZoneView, type ZoneCellView } from './fieldViewModel';

type ViewProp = ThrowZoneView | { kind: 'loading' } | { kind: 'error' };

interface Props {
  view: ViewProp;
  subjectName: string;
  season: number;
  onRetry?: () => void;
  attribution?: Attribution | null;
  sourceNote?: string | null;
  /** Header slot of the card, for example the season picker. */
  actions?: ReactNode;
}

// Viewport is 40 yd wide: 400 viewBox units at padding 0, rendered at 312 CSS px.
const LABEL_SIZE = panelLabelSize(400);
const LINE_GAP = 16;

const cellKey = (c: ZoneCellView) => `${c.lane}-${c.band}`;
const zoneName = (c: ZoneCellView) => `${c.laneLabel} · ${c.depthLabel}`;

/** vs-league line. The sign is printed, so it never rides on color. */
export function diffLine(c: ZoneCellView): string {
  const pts = formatPts(c.diff)?.replace(/ pts$/, '');
  if (pts == null) return DASH;
  if (pts.startsWith('+')) return `▲ ${pts}`;
  if (pts.startsWith('-')) return `▼ ${pts}`;
  return pts;
}

function cellLines(c: ZoneCellView): string[] {
  const lines = [`${c.compText} · ${c.attText}`, diffLine(c)];
  if (c.small) lines.push('Small sample');
  return lines;
}

interface PanelProps {
  cells: ZoneCellView[];
  title: string;
  description: string;
  heading: string;
  interactive: boolean;
  selection?: PlotSelection;
  summary?: string;
}

const cellLabel = (c: ZoneCellView) =>
  `${zoneName(c)}: ${c.compText} completion, ${c.attText}${c.small ? ', small sample' : ''}`;

function ZonePanel({ cells, title, description, heading, interactive, selection, summary }: PanelProps) {
  const summaryId = `${sanitizeId(useId())}-summary`;
  const active = selection?.activeKey != null ? cells.find((c) => cellKey(c) === selection.activeKey) : undefined;
  const figure = (
      <FootballField
        title={title}
        description={description}
        viewport={THROW_ZONE_VIEWPORT}
        showNumbers={false}
        padding={0}
        labelSize={LABEL_SIZE}
        interactive={interactive}
        summaryId={summary ? summaryId : undefined}
        className="viz-comparison-svg"
      >
        {cells.map((c) => {
          const rect = zoneRect(c.lane, c.band);
          const cx = rect.corners.reduce((s, p) => s + p.x, 0) / rect.corners.length;
          const cy = rect.corners.reduce((s, p) => s + p.y, 0) / rect.corners.length;
          const muted = c.small || c.tone == null;
          const key = cellKey(c);
          const isSelected = interactive && selection ? selection.isPinned(key) : false;
          const lines = cellLines(c);
          const polygon = (
            <Polygon points={rect.corners} edge="var(--viz-line)" dashed={c.small} />
          );
          const text = lines.map((line, i) => (
            <Annotation
              key={`${key}-${i}`}
              x={cx}
              y={cy}
              text={line}
              dy={(i - (lines.length - 1) / 2) * LINE_GAP + 4}
            />
          ));
          const cls = ['fv-cell', muted ? 'fv-cell--muted' : '', isSelected ? 'fv-cell--selected' : '']
            .filter(Boolean)
            .join(' ');
          if (!interactive) {
            return (
              <g key={key} className={cls} data-zone={key}>
                {polygon}
                {text}
              </g>
            );
          }
          const marks = selection
            ? selection.markProps(key, { label: cellLabel(c), focusable: true })
            : {};
          return (
            <g key={key} className={`${cls} viz-selectable viz-interactive`} data-zone={key} {...marks}>
              {polygon}
              {text}
            </g>
          );
        })}
      </FootballField>
  );
  return (
    <section className="fv-panel" aria-label={heading}>
      <h4 className="fv-panel-title">{heading}</h4>
      {selection ? (
        <div className="viz-figure" {...selection.rootProps}>
          {figure}
          {active ? <PlotTooltip selection={selection} title={zoneName(active)} lines={cellLines(active)} /> : null}
        </div>
      ) : (
        <div className="viz-figure">{figure}</div>
      )}
      {summary ? (
        <p className="viz-comparison-caption" id={summaryId}>
          {summary}
        </p>
      ) : null}
    </section>
  );
}

const epaCell = (c: ZoneCellView) => c.epaText.replace(/^EPA /, '');
const attCell = (c: ZoneCellView) => (c.attText === DASH ? DASH : String(c.attempts));
const diffCell = (c: ZoneCellView) => c.diffText.replace(/ vs league$/, '');

export function ThrowZoneGrid({ view, subjectName, season, onRetry, attribution, sourceNote, actions }: Props) {
  const selection = usePlotSelection();

  if (view.kind !== 'ready') {
    return (
      <FieldViewCard title="Throw zones" actions={actions}>
        <FieldViewStateNotice state={{ kind: view.kind }} noun="throw zones" subjectName={subjectName} season={season} onRetry={onRetry} />
      </FieldViewCard>
    );
  }

  const rateText = view.headlineText === DASH ? null : view.headlineText;
  const summary = [
    summarizeRate({
      subject: subjectName,
      metric: 'completion rate',
      value: rateText,
      n: view.attempts,
      thing: 'attempts',
      season: String(season),
    }),
    view.smallCount > 0 ? smallSampleLine(view.smallCount, view.smallCount === 1 ? 'zone under 10 attempts' : 'zones under 10 attempts') : null,
  ]
    .filter(Boolean)
    .join(' ');
  const leagueAttempts = view.leagueGrid.reduce((s, c) => s + c.attempts, 0);
  return (
    <FieldViewCard
      title="Throw zones"
      subtitle={`${view.attempts} attempts, ${view.headlineText} completion.`}
      actions={actions}
      footer={
        <>
          <p className="fv-note">
            Zones sit on a regular field. Each shows completion % and attempts, then ▲ or ▼ points vs the league rate for
            the same zone. Dashed outline: small sample.
          </p>
          <p className="fv-note">
            {view.notRecordedText ?? 'Not recorded: 0 attempts with no lane or air yards charted.'}
          </p>
          {view.footnote ? <p className="fv-note">{view.footnote}</p> : null}
          {view.seasonNote ? <p className="fv-note">{view.seasonNote}</p> : null}
          {sourceNote ? <p className="fv-note">{sourceNote}</p> : null}
          {attribution ? <AxAttribution ftn={attribution.ftn} ngs={attribution.ngs} /> : null}
        </>
      }
    >
      <div className="fv-panels">
        <ZonePanel
          cells={view.grid}
          heading={`${subjectName}, ${season}`}
          title={`Throw zones, ${subjectName}, ${season}`}
          description={`Throw zones, ${subjectName}, ${season}: 12 zones, ${view.attempts} attempts.`}
          interactive
          selection={selection}
          summary={summary}
        />
        <ZonePanel
          cells={view.leagueGrid}
          heading="League"
          title={`Throw zones, league, ${season}`}
          description={`Throw zones, league, ${season}: 12 zones, ${leagueAttempts} attempts.`}
          interactive={false}
        />
      </div>
      <table className="fv-table">
        <caption className="ax-sr-only">{`Throw zones by lane and depth, ${subjectName}, ${season}`}</caption>
        <thead>
          <tr>
            <th scope="col">Zone</th>
            <th scope="col">Att</th>
            <th scope="col">Comp %</th>
            <th scope="col">EPA</th>
            <th scope="col">vs league</th>
          </tr>
        </thead>
        <tbody>
          {view.grid.map((c) => {
            const key = cellKey(c);
            return (
              <tr key={key} className={selection.isPinned(key) ? 'fv-cell-selected' : undefined} data-selected={selection.isPinned(key)}>
                <th scope="row">{zoneName(c)}</th>
                <td>{attCell(c)}</td>
                <td>{c.compText}</td>
                <td>{epaCell(c)}</td>
                <td>{diffCell(c)}</td>
              </tr>
            );
          })}
          <tr>
            <th scope="row">Not recorded</th>
            <td>{view.notRecorded}</td>
            <td>{DASH}</td>
            <td>{DASH}</td>
            <td>{DASH}</td>
          </tr>
        </tbody>
      </table>
    </FieldViewCard>
  );
}
