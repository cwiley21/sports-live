import { Link, NavLink } from 'react-router-dom';
import { useBankroll } from '../../hooks/useBankrollQuery';
import { AccountMenu } from '../auth/AccountMenu';
import { useIsAuthed } from '../../auth/session';
import { PUBLIC_DEMO } from '../../config/demo';
import { PlayerSearch } from './PlayerSearch';
import { ThemeToggle } from './ThemeToggle';

function WalletWidget() {
  const { data } = useBankroll();
  if (!data) return null;
  const low = data.current_balance <= 0;
  return (
    <div
      className={`wallet-badge ${low ? 'low' : ''}`}
      title={`Week ${data.week} picks: ${data.picks_made}/${data.min_picks_per_week} min`}
    >
      <span className="wallet-balance num">{data.current_balance.toLocaleString()} pts</span>
      <span className="wallet-picks">
        {data.picks_made}/{data.min_picks_per_week} picks
      </span>
    </div>
  );
}

export function TopBar() {
  const isAuthed = useIsAuthed();
  return (
    <nav className="navbar">
      <div className="container">
        <div className="navbar-left">
          <h1 className="logo">
            <Link to="/scores">Sports Live</Link>
          </h1>
          <div className="nav-links">
            <NavLink to="/scores">Scores</NavLink>
            <NavLink to="/leagues">Leagues</NavLink>
            <NavLink to="/analytics">Analytics</NavLink>
            {!PUBLIC_DEMO && <NavLink to="/picks">Picks</NavLink>}
            {!PUBLIC_DEMO && <NavLink to="/stats">My Stats</NavLink>}
          </div>
        </div>
        <div className="navbar-right">
          {isAuthed && <WalletWidget />}
          <AccountMenu />
          <PlayerSearch />
          <ThemeToggle />
        </div>
      </div>
    </nav>
  );
}
