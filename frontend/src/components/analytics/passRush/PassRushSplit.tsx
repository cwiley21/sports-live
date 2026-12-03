import { useId } from 'react';
import {
  sanitizeId,
  ComparisonLayout,
  ComparisonPanel,
  buildPassRushScene,
  PASS_RUSH_VIEWPORT,
  PASS_RUSH_LEGEND,
  PASS_RUSH_CAPTION_A,
  PASS_RUSH_CAPTION_B,
} from '../../../viz';
import { HashBoxNote } from '../fieldViews/HashBoxNote';
import { PassRushMetrics } from './PassRushMetrics';
import { PassRushNotes, PassRushStateNotice } from './PassRushStates';
import type { PassRushView } from './passRushModel';
import '../../../styles/Analytics.css';

interface Props {
  view: PassRushView | { kind: 'loading' } | { kind: 'error' };
  onRetry?: () => void;
  title?: string;
  /** Set false when a parent card already supplies the heading. */
  showTitle?: boolean;
}

export function PassRushSplit({ view, onRetry, title = 'Pass rush: 4 vs 5+', showTitle = true }: Props) {
  const summaryId = `${sanitizeId(useId())}-summary`;
  if (view.kind !== 'ready') return <PassRushStateNotice state={view} onRetry={onRetry} />;
  const { headline } = view;
  const sid = view.summary ? summaryId : undefined;
  return (
    <div className="ax-pr-split">
      {showTitle ? <h3 className="ax-pr-heading">{title}</h3> : null}
      <ComparisonLayout>
        <ComparisonPanel
          scene={buildPassRushScene('four', { ballLateral: view.ballLateral })}
          viewport={PASS_RUSH_VIEWPORT}
          title={view.four.titleText}
          badge="Illustrative"
          titleLevel={4}
          caption={PASS_RUSH_CAPTION_A}
          legend={PASS_RUSH_LEGEND}
          metrics={<PassRushMetrics panel={view.four} />}
          summaryId={sid}
        />
        <ComparisonPanel
          scene={buildPassRushScene('five_plus', { ballLateral: view.ballLateral })}
          viewport={PASS_RUSH_VIEWPORT}
          title={view.fivePlus.titleText}
          badge="Illustrative"
          titleLevel={4}
          caption={PASS_RUSH_CAPTION_B}
          legend={PASS_RUSH_LEGEND}
          metrics={<PassRushMetrics panel={view.fivePlus} />}
          summaryId={sid}
        />
      </ComparisonLayout>
      {view.summary ? (
        <p className="ax-pr-body" id={summaryId}>
          {view.summary}
        </p>
      ) : null}
      <HashBoxNote note={view.hash} ftn={view.ftn} attribution={false} />
      {headline ? (
        <div className="ax-pr-headline">
          <p className="num ax-pr-display">{headline.text}</p>
          {headline.small ? <span className="viz-badge">Small sample</span> : null}
          {headline.note ? <p className="ax-note">{headline.note}</p> : null}
        </div>
      ) : null}
      <PassRushNotes
        footnote={view.footnote}
        smallSampleFootnote={view.smallSampleFootnote}
        sourceNote={view.sourceNote}
        disclaimer={view.disclaimer}
        ftn={view.ftn}
      />
    </div>
  );
}
