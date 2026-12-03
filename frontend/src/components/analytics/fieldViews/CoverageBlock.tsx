import { useId } from 'react';
import './coverage.css';
import {
  ComparisonLayout,
  ComparisonPanel,
  buildCoverageShell,
  isShellKey,
  PASS_RUSH_VIEWPORT,
  PASS_RUSH_LEGEND,
  sanitizeId,
} from '../../../viz';
import { HashBoxNote } from './HashBoxNote';
import { CoverageMetrics } from './CoverageMetrics';
import { CoverageNotes, CoverageStateNotice } from './CoverageStates';
import { CoverageShellLayers, CoverageLegendExtra, coverageShellSummary } from './CoverageShellLayers';
import type { CoverageView, CoveragePanel } from '../passRush/coverageModel';

type ReadyView = Extract<CoverageView, { kind: 'ready' }>;
export type CoverageBlockView = CoverageView | { kind: 'loading' } | { kind: 'error' };

const EXAMPLE_B = ' Example of the 5 or more rusher category, not a reconstruction of any play.';

function caption(panel: CoveragePanel, coverage: string, five: boolean): string {
  return `${panel.countLine}. Typical alignment for ${coverage}, not tracked.${five ? EXAMPLE_B : ''}`;
}

function Headline({ view }: { view: ReadyView }) {
  const { headline } = view;
  return (
    <>
      {headline ? (
        <div className="ax-pr-headline">
          <p className="num ax-pr-display">{headline.text}</p>
          {headline.small ? <span className="viz-badge">Small sample</span> : null}
          {headline.note ? <p className="ax-note">{headline.note}</p> : null}
        </div>
      ) : null}
      {view.mixNote ? <p className="ax-pr-body">{view.mixNote}</p> : null}
    </>
  );
}

function MetricPair({ view }: { view: ReadyView }) {
  const hashNote = <HashBoxNote note={view.hash} ftn={view.ftn} attribution={false} />;
  return (
    <div className="cov-other-pair">
      <div className="cov-other-col">
        <h4 className="ax-pr-heading">{view.four.titleText}</h4>
        {hashNote}
        <CoverageMetrics panel={view.four} />
      </div>
      <div className="cov-other-col">
        <h4 className="ax-pr-heading">{view.fivePlus.titleText}</h4>
        {hashNote}
        <CoverageMetrics panel={view.fivePlus} />
      </div>
    </div>
  );
}

interface Props {
  view: CoverageBlockView;
  /** Selected tab id: a shell key or 'other'. */
  coverageKey: string;
  onRetry?: () => void;
}

/** Body of a selected coverage tab: the shell panel pair, or the metric table for Other. */
export function CoverageBlock({ view, coverageKey, onRetry }: Props) {
  const summaryId = `${sanitizeId(useId())}-summary`;
  if (view.kind !== 'ready') return <CoverageStateNotice state={view} onRetry={onRetry} />;
  const hashNote = <HashBoxNote note={view.hash} ftn={view.ftn} attribution={false} />;

  if (view.isOther || !isShellKey(coverageKey)) {
    return (
      <div className="cov-block">
        <MetricPair view={view} />
        {view.otherList ? <p className="ax-pr-body">{view.otherList}</p> : null}
        <Headline view={view} />
        <CoverageNotes view={view} />
      </div>
    );
  }

  const opts = { ballLateral: view.ballLateral };
  const shellA = buildCoverageShell(coverageKey, 'four', opts);
  const shellB = buildCoverageShell(coverageKey, 'five_plus', opts);
  return (
    <div className="cov-block">
      <ComparisonLayout>
        <ComparisonPanel
          scene={shellA.scene}
          viewport={PASS_RUSH_VIEWPORT}
          title={view.four.titleText}
          summaryId={summaryId}
          badge="Illustrative"
          titleLevel={4}
          caption={caption(view.four, view.coverageLabel, false)}
          legend={PASS_RUSH_LEGEND}
          legendExtra={<CoverageLegendExtra />}
          shell={<CoverageShellLayers shell={shellA} />}
          metrics={
            <>
              {hashNote}
              <CoverageMetrics panel={view.four} />
            </>
          }
        />
        <ComparisonPanel
          scene={shellB.scene}
          viewport={PASS_RUSH_VIEWPORT}
          title={view.fivePlus.titleText}
          summaryId={summaryId}
          badge="Illustrative"
          titleLevel={4}
          caption={caption(view.fivePlus, view.coverageLabel, true)}
          legend={PASS_RUSH_LEGEND}
          legendExtra={<CoverageLegendExtra />}
          shell={<CoverageShellLayers shell={shellB} />}
          metrics={
            <>
              {hashNote}
              <CoverageMetrics panel={view.fivePlus} />
            </>
          }
        />
      </ComparisonLayout>
      <p className="viz-comparison-caption" id={summaryId}>
        {coverageShellSummary(view.coverageLabel, view.seasonLabel, [view.four, view.fivePlus])}
      </p>
      <Headline view={view} />
      <CoverageNotes view={view} />
    </div>
  );
}

/** Offense or QB results for Matchups: two metric blocks, no field. */
export function CoverageResultsPair({
  view,
  heading,
  onRetry,
}: {
  view: CoverageBlockView;
  heading: string;
  onRetry?: () => void;
}) {
  if (view.kind !== 'ready') return <CoverageStateNotice state={view} onRetry={onRetry} />;
  return (
    <div className="cov-block">
      <h4 className="ax-pr-heading">{heading}</h4>
      <MetricPair view={view} />
      <CoverageNotes view={view} />
    </div>
  );
}
