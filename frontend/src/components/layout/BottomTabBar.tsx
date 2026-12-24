import { useEffect, useState } from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import { signOut, useIsAuthed } from '../../auth/session';
import { PUBLIC_DEMO } from '../../config/demo';
import '../../styles/Account.css';

const ERROR_VISIBLE_MS = 6000;

export function BottomTabBar() {
  const isAuthed = useIsAuthed();
  const navigate = useNavigate();
  const [signOutFailed, setSignOutFailed] = useState(false);

  useEffect(() => {
    if (!signOutFailed) return;
    const timer = setTimeout(() => setSignOutFailed(false), ERROR_VISIBLE_MS);
    return () => clearTimeout(timer);
  }, [signOutFailed]);

  const handleSignOut = async () => {
    setSignOutFailed(false);
    if (await signOut()) {
      navigate('/scores');
    } else {
      setSignOutFailed(true);
    }
  };

  return (
    <nav className="bottom-tabbar" aria-label="Primary">
      {signOutFailed && (
        <div className="bottom-tabbar-error" role="alert">
          Could not sign out. You are still signed in. Please try again.
        </div>
      )}
      <NavLink to="/scores">Scores</NavLink>
      <NavLink to="/leagues">Leagues</NavLink>
      <NavLink to="/analytics">Analytics</NavLink>
      {!PUBLIC_DEMO && <NavLink to="/picks">Picks</NavLink>}
      {!PUBLIC_DEMO && <NavLink to="/stats">My Stats</NavLink>}
      {!PUBLIC_DEMO &&
        (isAuthed ? (
          <button type="button" onClick={() => void handleSignOut()}>
            Sign out
          </button>
        ) : (
          <NavLink to="/login">Sign in</NavLink>
        ))}
    </nav>
  );
}
