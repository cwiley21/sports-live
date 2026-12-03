import { useId, type ReactNode } from 'react';
import './fieldViews.css';
import {
  Annotation,
  Arrow,
  FootballField,
  GAP_POINTS,
  Marker,
  RUN_GAP_VIEWPORT,
  RUN_GAP_ORIGIN,
  fieldViewWorld,
  panelLabelSize,
  sanitizeId,
  summarizeRate,
} from '../../../viz';
import type { Attribution } from '../../../api/nflAnalytics';
import { AxAttribution } from '../AxAttribution';
import { FieldViewCard } from './FieldViewCard';
import { FieldViewStateNotice } from './FieldViewStates';
import { HashBoxNote, ballSpotLateral } from './HashBoxNote';
import { DASH, type GapArrowView, type HashNote, type RunGapView } from './fieldViewModel';

type ViewProp = RunGapView | { kind: 'loading' } | { kind: 'error' };

interface Props {
  view: ViewProp;
  hashNote: HashNote;
  subjectName: string;
  season: number;
  onRetry?: () => void;
  attribution?: Attribution | null;
  /** Header slot of the card, for example the season picker. */
  actions?: ReactNode;
}

// Viewport is 40 yd wide: 400 viewBox units at padding 0, rendered at 312 CSS px.
const LABEL_SIZE = panelLabelSize(400);
const HEAD_TRIM = 8;

const FILL: Record<GapArrowView['fill'], string> = {
  'above-league': 'var(--viz-above-league)',
  'below-league': 'var(--viz-below-league)',
  white: 'var(--viz-white)',
};

const SHORT: Record<string, string> = {
  left_end: 'LE',
  left_tackle: 'LT',
  left_guard: 'LG',
  middle: 'MID',
  right_guard: 'RG',
  right_tackle: 'RT',
  right_end: 'RE',
};

export function RunGapArrows({ view, hashNote, subjectName, season, onRetry, attribution, actions }: Props) {
  const summaryId = `${sanitizeId(useId())}-summary`;
  if (view.kind !== 'ready') {
    return (
      <FieldViewCard title="Run gaps" actions={actions}>
        <FieldViewStateNotice
          state={{ kind: view.kind }}
          noun="run gaps"
          subjectName={subjectName}
          season={season}
          onRetry={onRetry}
        />
      </FieldViewCard>
    );
  }

  const lateral = ballSpotLateral(hashNote.ballHash);
  const ball = fieldViewWorld(lateral, 0);
  const ftn = attribution?.ftn ?? false;
  const description = `Run gaps, ${subjectName}, ${season}: ${view.arrows.length} gaps drawn, ${view.carries} carries.`;
  const summary = summarizeRate({
    subject: subjectName,
    metric: 'yards per carry',
    value: view.headlineYpc === DASH ? null : view.headlineYpc,
    n: view.carries,
    thing: 'carries',
    season: String(season),
  });
  const notRecordedText = `Not recorded: ${view.notRecordedCarries} carries.`;

  return (
    <FieldViewCard
      title="Run gaps"
      subtitle={`${view.carries} carries, ${view.headlineYpc} YPC.`}
      actions={actions}
      footer={
        <>
          <p className="fv-note">
            Blue: above league. Red-orange: below league. White: at league or not compared. Width is the share of carries.
          </p>
          {view.undrawn.map((u) => (
            <p key={u.key} className="fv-note">
              {u.text}
            </p>
          ))}
          <HashBoxNote note={hashNote} ftn={false} />
          {view.footnote ? <p className="fv-note">{view.footnote}</p> : null}
          {view.seasonNote ? <p className="fv-note">{view.seasonNote}</p> : null}
          {attribution ? <AxAttribution ftn={ftn} ngs={attribution.ngs} ftnLabel={ftn ? 'Charted fields: FTN Data (CC BY-SA 4.0) via nflverse.' : undefined} /> : null}
        </>
      }
    >
      <section className="fv-panel" aria-label={`${subjectName}, ${season}`}>
        <div className="viz-figure">
        <FootballField
          title={`Run gaps, ${subjectName}, ${season}`}
          description={description}
          viewport={RUN_GAP_VIEWPORT}
          showNumbers={false}
          padding={0}
          labelSize={LABEL_SIZE}
          summaryId={summaryId}
          className="viz-comparison-svg"
        >
          {view.arrows.map((a) => {
            const to = GAP_POINTS[a.key as keyof typeof GAP_POINTS];
            return (
              <g key={a.key} data-gap={a.key} data-width={a.width} aria-label={a.text}>
                <Arrow from={RUN_GAP_ORIGIN} to={to} trimEnd={HEAD_TRIM} tone="secondary" width={a.width} fill={FILL[a.fill]} />
              </g>
            );
          })}
          <Marker x={RUN_GAP_ORIGIN.x} y={RUN_GAP_ORIGIN.y} r={5} shape="circle" tone="secondary" label="Backfield" />
          {view.arrows.map((a) => {
            const to = GAP_POINTS[a.key as keyof typeof GAP_POINTS];
            const cls = a.small ? 'fv-gap-label fv-gap-label--small' : 'fv-gap-label';
            return (
              <g key={`${a.key}-label`} className={cls}>
                <Annotation x={to.x} y={to.y} text={SHORT[a.key] ?? a.label} dy={-26} />
                <Annotation x={to.x} y={to.y} text={`${a.carries} car`} dy={-14} />
              </g>
            );
          })}
          {hashNote.charted ? (
            <g className="fv-ball-ring">
              <Marker x={ball.x} y={ball.y} r={11} shape="circle" tone="primary" />
            </g>
          ) : null}
          <g className="fv-ball-spot" data-lateral={lateral.toFixed(3)}>
            <Marker
              x={ball.x}
              y={ball.y}
              r={6}
              shape="circle"
              tone="primary"
              label={hashNote.charted ? 'Ball spot' : 'Ball spot: not charted'}
            />
          </g>
        </FootballField>
        </div>
        <p className="viz-comparison-caption" id={summaryId}>
          {summary}
        </p>
      </section>
      <dl className="fv-dl" aria-label={`Run gaps by bucket, ${subjectName}, ${season}`}>
        {view.arrows.map((a) => (
          <div key={a.key}>
            <dt>{a.label}</dt>
            <dd className={a.small ? 'fv-dd--small' : undefined}>
              {a.text}
              {a.small ? <> <span className="viz-badge">Small sample</span></> : null}
            </dd>
          </div>
        ))}
        {view.undrawn.map((u) => (
          <div key={u.key}>
            <dt>{u.key === 'left_unknown_gap' ? 'Left (gap not recorded)' : 'Right (gap not recorded)'}</dt>
            <dd>{u.text}</dd>
          </div>
        ))}
        <div>
          <dt>Not recorded</dt>
          <dd>{notRecordedText}</dd>
        </div>
      </dl>
    </FieldViewCard>
  );
}
