import { Link } from 'react-router-dom';
import '../../styles/Lab.css';
import { ExportsPanel } from './ExportsPanel';
import { RunBuilder } from './RunBuilder';
import { RunDetail } from './RunDetail';
import { RunsList } from './RunsList';

interface LabTabProps {
  /** Parsed ?view= (only 'exports' is known). Shows the exports view. */
  view: 'exports' | null;
  /** Parsed &run= id. Mounted by plan 15.1-25; the runs list shows until then. */
  runId: number | null;
}

function LabViews({ current }: { current: 'runs' | 'exports' }) {
  return (
    <nav className="lab-nav" aria-label="Lab views">
      <Link
        to={{ pathname: '/analytics', search: '?tab=lab' }}
        className="lab-nav__link"
        aria-current={current === 'runs' ? 'page' : undefined}
      >
        Runs and builder
      </Link>
      <Link
        to={{ pathname: '/analytics', search: '?tab=lab&view=exports' }}
        className="lab-nav__link"
        aria-current={current === 'exports' ? 'page' : undefined}
      >
        Exports
      </Link>
    </nav>
  );
}

export function LabTab({ view, runId }: LabTabProps) {
  // Private runs do not survive an account or role change: every Lab key carries the viewer and
  // role scope (useLabScope), and auth/session.ts drops old Lab entries as soon as the scope changes.
  return (
    <div className="lab">
      {runId !== null ? (
        <RunDetail runId={runId} />
      ) : view === 'exports' ? (
        <>
          <LabViews current="exports" />
          <ExportsPanel />
        </>
      ) : (
        <>
          <LabViews current="runs" />
          <RunBuilder />
          <RunsList />
        </>
      )}
    </div>
  );
}
