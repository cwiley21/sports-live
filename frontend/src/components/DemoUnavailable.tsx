import { Link } from 'react-router-dom';
import { DEMO_VIDEO_URL } from '../config/demo';
import { useDocumentTitle } from '../hooks/useDocumentTitle';

/** Route element shown in the public demo for features that need sign-in. */
export function DemoUnavailable() {
  useDocumentTitle('Not available in the live demo');
  return (
    <div className="page">
      <div className="swiss-state-shell">
        <h1>Not available in the live demo</h1>
        <p>
          This feature requires signing in. It works when you run the app locally.
        </p>
        <div className="swiss-state-actions">
          <Link className="swiss-btn-primary" to="/scores">Back to scores</Link>
          {DEMO_VIDEO_URL && (
            <a className="swiss-btn-secondary" href={DEMO_VIDEO_URL} target="_blank" rel="noopener noreferrer">
              Watch the demo video
            </a>
          )}
        </div>
      </div>
    </div>
  );
}

export default DemoUnavailable;
