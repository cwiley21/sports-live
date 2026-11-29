import { AxAttribution } from '../AxAttribution';
import { AxSkeleton } from '../AxStates';
import type { PassRushView } from './passRushModel';

export type PassRushNoticeState =
  | { kind: 'loading' }
  | { kind: 'error' }
  | Exclude<PassRushView, { kind: 'ready' }>;

export function PassRushStateNotice({ state, onRetry }: { state: PassRushNoticeState; onRetry?: () => void }) {
  switch (state.kind) {
    case 'loading':
      return (
        <div className="ax-pr-frame">
          <AxSkeleton label="Loading pass-rush split" />
        </div>
      );
    case 'error':
      return (
        <div className="ax-pr-frame ax-pr-error" role="alert">
          <p className="ax-pr-errtext">Pass-rush split didn't load.</p>
          <button type="button" className="ax-pr-retry" onClick={onRetry}>
            Retry pass-rush split
          </button>
        </div>
      );
    case 'empty':
      return (
        <div className="ax-pr-frame">
          <h4 className="ax-pr-heading">{state.heading}</h4>
          <p className="ax-note">{state.body}</p>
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
  footnote: string | null;
  smallSampleFootnote: string | null;
  sourceNote: string | null;
  disclaimer: string;
  ftn: boolean;
}

export function PassRushNotes({ footnote, smallSampleFootnote, sourceNote, disclaimer, ftn }: NotesProps) {
  return (
    <div className="ax-pr-notes">
      {sourceNote ? <p className="ax-pr-body">{sourceNote}</p> : null}
      {smallSampleFootnote ? <p className="ax-note">{smallSampleFootnote}</p> : null}
      {footnote ? <p className="ax-note">{footnote}</p> : null}
      <p className="ax-note">{disclaimer}</p>
      {ftn ? (
        <AxAttribution ftn ngs={false} ftnLabel="Rusher counts: FTN Data (CC BY-SA 4.0) via nflverse." />
      ) : null}
    </div>
  );
}
