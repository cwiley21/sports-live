import { useId, type ReactNode } from 'react';
import './fieldViews.css';
import {
  Annotation,
  FootballField,
  Path,
  ROUTE_STEM,
  ROUTE_TREE_VIEWPORT,
  panelLabelSize,
  routeTemplateFor,
  sanitizeId,
} from '../../../viz';
import type { RouteRow, RoutesResponse } from '../../../api/nflAnalytics';
import { AxAttribution } from '../AxAttribution';
import { FieldViewCard } from './FieldViewCard';
import { FieldViewStateNotice } from './FieldViewStates';
import { DASH } from './fieldViewModel';

type ViewProp = RoutesResponse | { kind: 'loading' } | { kind: 'error' };

interface Props {
  view: ViewProp;
  /** From routeSeasonPlan: "Last completed season (YYYY)" when a fallback season is shown. */
  seasonLabel?: string | null;
  subjectName: string;
  season: number;
  onRetry?: () => void;
  /** Header slot of the card, for example the season picker. */
  actions?: ReactNode;
}

// Viewport is 40 yd wide: 400 viewBox units at padding 0, rendered at 312 CSS px.
const LABEL_SIZE = panelLabelSize(400);
const CAPTION = 'Illustrative route shapes, not tracked paths.';

const templateKey = (route: string) => route.trim().toUpperCase();

export function routeLabel(r: RouteRow): string {
  const catchPct = r.targets > 0 ? `${((r.catches / r.targets) * 100).toFixed(1)}%` : DASH;
  const epa = r.epa_per_target == null ? DASH : r.epa_per_target.toFixed(2);
  return `${r.route} · ${r.targets} tgt · ${catchPct} catch · ${epa} EPA/tgt`;
}

export function RouteTree({ view, seasonLabel, subjectName, season, onRetry, actions }: Props) {
  const summaryId = `${sanitizeId(useId())}-summary`;
  if ('kind' in view) {
    return (
      <FieldViewCard title="Routes" actions={actions}>
        <FieldViewStateNotice state={{ kind: view.kind }} noun="routes" subjectName={subjectName} season={season} onRetry={onRetry} />
      </FieldViewCard>
    );
  }
  if (!view.available) {
    return (
      <FieldViewCard title="Routes" actions={actions}>
        <FieldViewStateNotice state={{ kind: 'unavailable' }} noun="routes" subjectName={subjectName} season={season} />
      </FieldViewCard>
    );
  }
  if (view.routes.length === 0 || !view.total || view.total.targets <= 0) {
    return (
      <FieldViewCard title="Routes" actions={actions}>
        <FieldViewStateNotice state={{ kind: 'empty' }} noun="routes" subjectName={subjectName} season={season} />
      </FieldViewCard>
    );
  }

  const description = `Illustrative route tree, ${subjectName}, ${seasonLabel ?? view.season}: ${view.routes.length} routes, ${view.total.targets} targets.`;
  const summary = `${subjectName}: ${view.total.targets} targets in ${seasonLabel ?? view.season}. ${CAPTION}`;
  return (
    <FieldViewCard
      title={<>Routes <span className="viz-badge">Illustrative</span></>}
      ariaLabel="Routes"
      subtitle={
        <>
          {seasonLabel ? <span className="fv-card-line">{seasonLabel}</span> : null}
          <span className="fv-card-line">{`${view.total.targets} targets.`}</span>
        </>
      }
      actions={actions}
      footer={
        <>
          {view.source_note ? <p className="fv-note">{view.source_note}</p> : null}
          <AxAttribution ftn={view.attribution.ftn} ngs={view.attribution.ngs} />
        </>
      }
    >
      <section className="fv-panel fv-route" aria-label={`${subjectName} routes`}>
        <div className="viz-figure">
        <FootballField
          title={`Route tree, ${subjectName}, ${seasonLabel ?? view.season}`}
          description={description}
          viewport={ROUTE_TREE_VIEWPORT}
          showNumbers={false}
          padding={0}
          labelSize={LABEL_SIZE}
          summaryId={summaryId}
          className="viz-comparison-svg"
        >
          <Path points={[...ROUTE_STEM]} tone="secondary" />
          {view.routes.map((r, i) => {
            const pts = routeTemplateFor(templateKey(r.route));
            const end = pts[pts.length - 1];
            return (
              <g key={`${r.route}-${i}`} className="fv-route-branch" data-route={r.route}>
                <Path points={[...pts]} tone="secondary" />
                <g className="fv-route-label">
                  <Annotation x={end.x} y={end.y} text={r.route} dy={-4} />
                </g>
              </g>
            );
          })}
        </FootballField>
        </div>
        <p className="viz-comparison-caption" id={summaryId}>
          {summary}
        </p>
      </section>
      <dl className="fv-dl" aria-label={`Routes, ${subjectName}, ${seasonLabel ?? view.season}`}>
        {view.routes.map((r, i) => (
          <div key={`${r.route}-${i}`}>
            <dt>{r.route}</dt>
            <dd>{routeLabel(r)}</dd>
          </div>
        ))}
      </dl>
    </FieldViewCard>
  );
}
