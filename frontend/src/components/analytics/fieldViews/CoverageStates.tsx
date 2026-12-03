import './coverage.css';
import { AxAttribution } from '../AxAttribution';
import { AxSkeleton } from '../AxStates';

export type CoverageNoticeState =
  | { kind: 'loading' }
  | { kind: 'error' }
  | { kind: 'not_charted'; message: string }
  | { kind: 'unavailable'; message: string }
  | { kind: 'empty'; message: string };

export function CoverageStateNotice({ state, onRetry }: { state: CoverageNoticeState; onRetry?: () => void }) {
  switch (state.kind) {
    case 'loading':
      return (
        <div className="ax-pr-frame">
          <AxSkeleton label="Loading coverage split" />
        </div>
      );
    case 'error':
      return (
        <div className="ax-pr-frame ax-pr-error" role="alert">
          <p className="ax-pr-errtext">Coverage split didn't load.</p>
          <button type="button" className="ax-pr-retry" onClick={onRetry}>
            Retry coverage split
          </button>
        </div>
      );
    default:
      return (
        <div className="ax-pr-frame">
          <p className="ax-note">{state.message}</p>
        </div>
      );
  }
}

interface NotesProps {
  fallbackNote: string | null;
  sourceNote: string | null;
  unlabelledNote: string | null;
  smallSampleFootnote: string | null;
  notShownFootnote: string | null;
  disclaimer: string;
  ftn: boolean;
}

export const COVERAGE_FTN_LABEL =
  'Coverage labels: nflverse participation. Rusher counts: FTN Data (CC BY-SA 4.0) via nflverse.';

export function CoverageNotes({ view }: { view: NotesProps }) {
  return (
    <div className="cov-notes">
      {view.fallbackNote ? <p className="ax-note">{view.fallbackNote}</p> : null}
      {view.sourceNote ? <p className="ax-pr-body">{view.sourceNote}</p> : null}
      {view.unlabelledNote ? <p className="ax-note">{view.unlabelledNote}</p> : null}
      {view.smallSampleFootnote ? <p className="ax-note">{view.smallSampleFootnote}</p> : null}
      {view.notShownFootnote ? <p className="ax-note">{view.notShownFootnote}</p> : null}
      <p className="ax-note">{view.disclaimer}</p>
      {view.ftn ? <AxAttribution ftn ngs={false} ftnLabel={COVERAGE_FTN_LABEL} /> : null}
    </div>
  );
}
