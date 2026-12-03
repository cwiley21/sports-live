import { PassRushMetrics } from '../passRush/PassRushMetrics';
import { PassRushNotes, PassRushStateNotice } from '../passRush/PassRushStates';
import type { PassRushPanel, PassRushView } from '../passRush/passRushModel';
import { RateBars } from './RateBars';

interface Props {
  title: string;
  view: PassRushView | { kind: 'loading' } | { kind: 'error' };
  onRetry?: () => void;
  /** id placed on the visible summary paragraph so callers can reference it. */
  summaryId?: string;
}

function Bucket({ heading, panel }: { heading: string; panel: PassRushPanel }) {
  return (
    <section className="ax-mu-bucket" aria-label={heading}>
      <h4 className="ax-pr-heading">{heading}</h4>
      <PassRushMetrics panel={panel} />
      <RateBars
        label="Comp %"
        rate={panel.rate}
        rateText={panel.rateText}
        leagueRate={panel.leagueRate}
        vsLeaguePts={panel.vsLeaguePts}
      />
    </section>
  );
}

/** One side of the matchup (312px column). Props only: MatchupView owns all data access. */
export function MatchupSide({ title, view, onRetry, summaryId }: Props) {
  return (
    <div className="ax-mu-side">
      <h3 className="ax-pr-heading">{title}</h3>
      {view.kind !== 'ready' ? (
        <PassRushStateNotice state={view} onRetry={onRetry} />
      ) : (
        <>
          {view.summary ? <p className="ax-pr-body" id={summaryId}>{view.summary}</p> : null}
          <Bucket heading="4 rushers" panel={view.four} />
          <Bucket heading="5+ rushers" panel={view.fivePlus} />
          {view.headline ? (
            <div className="ax-pr-headline">
              <p className="num ax-pr-display">{view.headline.text}</p>
              {view.headline.small ? <span className="viz-badge">Small sample</span> : null}
              {view.headline.note ? <p className="ax-note">{view.headline.note}</p> : null}
            </div>
          ) : null}
          <PassRushNotes
            footnote={view.footnote}
            smallSampleFootnote={view.smallSampleFootnote}
            sourceNote={view.sourceNote}
            disclaimer={view.disclaimer}
            ftn={view.ftn}
          />
        </>
      )}
    </div>
  );
}
