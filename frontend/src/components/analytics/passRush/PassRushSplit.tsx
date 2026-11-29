import {
  ComparisonLayout,
  ComparisonPanel,
  buildPassRushScene,
  PASS_RUSH_VIEWPORT,
  PASS_RUSH_LEGEND,
  PASS_RUSH_CAPTION_B,
} from '../../../viz';
import { PassRushMetrics } from './PassRushMetrics';
import { PassRushNotes, PassRushStateNotice } from './PassRushStates';
import type { PassRushView } from './passRushModel';

interface Props {
  view: PassRushView | { kind: 'loading' } | { kind: 'error' };
  onRetry?: () => void;
  title?: string;
}

export function PassRushSplit({ view, onRetry, title = 'Pass rush: 4 vs 5+' }: Props) {
  if (view.kind !== 'ready') return <PassRushStateNotice state={view} onRetry={onRetry} />;
  const { headline } = view;
  return (
    <div className="ax-pr-split">
      <h3 className="ax-pr-heading">{title}</h3>
      <ComparisonLayout>
        <ComparisonPanel
          scene={buildPassRushScene('four')}
          viewport={PASS_RUSH_VIEWPORT}
          title={view.four.titleText}
          badge="Illustrative"
          titleLevel={4}
          legend={PASS_RUSH_LEGEND}
          metrics={<PassRushMetrics panel={view.four} />}
        />
        <ComparisonPanel
          scene={buildPassRushScene('five_plus')}
          viewport={PASS_RUSH_VIEWPORT}
          title={view.fivePlus.titleText}
          badge="Illustrative"
          titleLevel={4}
          caption={PASS_RUSH_CAPTION_B}
          legend={PASS_RUSH_LEGEND}
          metrics={<PassRushMetrics panel={view.fivePlus} />}
        />
      </ComparisonLayout>
      {headline ? (
        <div className="ax-pr-headline">
          <p className="num ax-pr-display">{headline.text}</p>
          {headline.small ? <span className="viz-badge">Small sample</span> : null}
          {headline.note ? <p className="ax-note">{headline.note}</p> : null}
        </div>
      ) : null}
      {view.summary ? <p className="ax-pr-body">{view.summary}</p> : null}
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
