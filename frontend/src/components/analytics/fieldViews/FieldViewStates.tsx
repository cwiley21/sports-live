import './fieldViews.css';
import { AxSkeleton } from '../AxStates';

export type FieldViewNoun = 'throw zones' | 'run gaps' | 'routes' | 'drives';

export type FieldViewNoticeState =
  | { kind: 'loading' }
  | { kind: 'error' }
  | { kind: 'empty' }
  | { kind: 'unavailable' };

const SENTENCE: Record<FieldViewNoun, string> = {
  'throw zones': 'Throw zones',
  'run gaps': 'Run gaps',
  routes: 'Routes',
  drives: 'Drives',
};

const THING: Record<FieldViewNoun, string> = {
  'throw zones': 'passes',
  'run gaps': 'carries',
  routes: 'targets',
  drives: 'drives',
};

interface Props {
  state: FieldViewNoticeState;
  noun: FieldViewNoun;
  subjectName?: string;
  season?: number | null;
  onRetry?: () => void;
}

export function FieldViewStateNotice({ state, noun, subjectName = 'This subject', season, onRetry }: Props) {
  const seasonText = season ?? 'this season';
  switch (state.kind) {
    case 'loading':
      return (
        <div className="fv-frame">
          <AxSkeleton label={`Loading ${noun}`} />
        </div>
      );
    case 'error':
      return (
        <div className="fv-frame" role="alert">
          <p className="fv-error-text">{`${SENTENCE[noun]} didn't load.`}</p>
          <button type="button" className="fv-retry" onClick={onRetry}>
            {`Retry ${noun}`}
          </button>
        </div>
      );
    case 'empty':
      return (
        <div className="fv-frame">
          <h4 className="fv-heading">{`No ${noun} for this season.`}</h4>
          <p className="fv-note">{`${subjectName} has no charted ${THING[noun]} in ${seasonText}. Pick another season from the list.`}</p>
        </div>
      );
    default:
      return (
        <div className="fv-frame">
          <p className="fv-note">{`${subjectName} has no ${noun} charted for ${seasonText}.`}</p>
        </div>
      );
  }
}
