import { Link } from 'react-router-dom';

export function AdminForbidden() {
  return (
    <main className="empty-state" role="main">
      <h1>403: Admins only</h1>
      <p>Your account does not have access to this page.</p>
      <Link to="/">Go to Scores</Link>
    </main>
  );
}
