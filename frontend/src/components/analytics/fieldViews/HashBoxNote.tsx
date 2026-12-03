import './fieldViews.css';
import { ballSpotX, localLateral } from '../../../viz';
import { AxAttribution } from '../AxAttribution';
import type { HashNote } from './fieldViewModel';

/** Lateral yards from field center for the ball spot of a hash (M and missing give 0). */
export function ballSpotLateral(hash: 'L' | 'M' | 'R' | null | undefined): number {
  return localLateral(ballSpotX(hash));
}

interface Props {
  note: HashNote;
  /** attribution.ftn: charted fields are showing. */
  ftn: boolean;
  /** Set false when the page already shows the FTN line. */
  attribution?: boolean;
}

export function HashBoxNote({ note, ftn, attribution = true }: Props) {
  return (
    <div className="fv-hash-note">
      {note.charted ? (
        <p className="fv-note">{note.label}</p>
      ) : (
        <>
          <p className="fv-note">
            <span className="viz-badge">Illustrative</span> {note.ballLabel}
          </p>
          <p className="fv-note">{note.label}</p>
        </>
      )}
      {note.boxText ? <p className="fv-note">{note.boxText}</p> : null}
      {ftn && attribution ? (
        <AxAttribution ftn ngs={false} ftnLabel="Charted fields: FTN Data (CC BY-SA 4.0) via nflverse." />
      ) : null}
    </div>
  );
}
