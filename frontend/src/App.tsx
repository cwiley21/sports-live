import './App.css';
import { Suspense, lazy, useEffect } from 'react';
import { QueryClientProvider } from '@tanstack/react-query';
import { Link, Navigate, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom';
import { ScoresPage } from './pages/ScoresPage';
import { LoginPage } from './pages/LoginPage';
import LeaguesPage from './pages/LeaguesPage';
import { AuthCallbackPage } from './pages/AuthCallbackPage';
import { AdminPage, AnalyticsPage, GameDetail, MyStatsPage, PicksPage, PlayerPage, SportradarPreviewPage, TeamPage } from './routes/lazyPages';
import { PageSkeleton } from './components/PageSkeleton';
import { TopBar } from './components/layout/TopBar';
import { BottomTabBar } from './components/layout/BottomTabBar';
import { RequireAuth } from './components/auth/RequireAuth';
import { RequireRole } from './components/auth/RequireRole';
import { SportradarPreviewGate } from './components/auth/SportradarPreviewGate';
import { useSessionBootstrap } from './auth/session';
import { PUBLIC_DEMO } from './config/demo';
import { DemoUnavailable } from './components/DemoUnavailable';
import { useAppStore } from './store/appStore';
import { gamePath, isSportId, type SportId } from './config/sports';
import { queryClient } from './config/queryClient';
import { routeTitle, useDocumentTitle } from './hooks/useDocumentTitle';

// Dev-only viz playground. With import.meta.env.DEV false the whole ternary folds to null in
// production, so the path string, the dynamic import and the chunk never ship.
const DEV_VIZ = import.meta.env.DEV
  ? { path: '/dev/viz', Page: lazy(() => import('./pages/dev/VizPlayground').then((m) => ({ default: m.VizPlayground }))) }
  : null;

export function devRoutes(isDev: boolean, dev = DEV_VIZ) {
  return isDev && dev ? <Route path={dev.path} element={<dev.Page />} /> : null;
}

function GameDetailRoute() {
  const { sport, id } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const setSport = useAppStore((s) => s.setSport);
  const valid = isSportId(sport);

  useEffect(() => {
    if (valid) setSport(sport);
  }, [valid, sport, setSport]);

  if (!valid || !id) {
    return (
      <div className="page">
        <div className="error" role="alert">
          Game not found. <Link to="/scores">Back to scores</Link>
        </div>
      </div>
    );
  }

  // A fresh tab has no history entry to go back to, so fall back to the scoreboard.
  const onBack = () => (location.key === 'default' ? navigate('/scores') : navigate(-1));
  return <GameDetail gameId={id} onBack={onBack} sport={sport} />;
}

/** Old links were /games/:id with the sport only in router state; keep them working. */
function LegacyGameRoute() {
  const { id } = useParams();
  const location = useLocation();
  const storeSport = useAppStore((s) => s.sport);
  const sport: SportId = (location.state as { sport?: SportId } | null)?.sport ?? storeSport ?? 'nfl';
  if (!id) return <Navigate to="/scores" replace />;
  return <Navigate to={gamePath(sport, id)} replace />;
}

function PlayerRoute() {
  const { sport, espnId } = useParams();
  if (!isSportId(sport) || !espnId) return <Navigate to="/scores" replace />;
  return <PlayerPage sport={sport} espnId={espnId} />;
}

function TeamRoute() {
  const { sport, teamId } = useParams();
  if (!sport || !teamId) return <Navigate to="/scores" replace />;
  // Keyed per team so local state (disclosure, highlight, lock) and placeholder data never carry over.
  return <TeamPage key={`${sport}:${teamId}`} sport={sport} teamId={teamId} />;
}

function LoginRoute() {
  const authStatus = useAppStore((s) => s.authStatus);
  if (authStatus === 'authenticated') return <Navigate to="/picks" replace />;
  return <LoginPage />;
}

function RouteTitle({ title }: { title: string | null }) {
  useDocumentTitle(title);
  return null;
}

function Shell() {
  useSessionBootstrap();
  const { pathname } = useLocation();
  const title = routeTitle(pathname);
  return (
    <div className={PUBLIC_DEMO ? 'app app--demo' : 'app'}>
      {title !== undefined && <RouteTitle title={title} />}
      <a className="skip-link" href="#main-content">Skip to content</a>
      <TopBar />
      <main id="main-content" tabIndex={-1}>
        <Suspense fallback={<PageSkeleton />}>
        <Routes>
          <Route path="/" element={<Navigate to="/scores" replace />} />
          <Route path="/scores" element={<ScoresPage />} />
          <Route path="/leagues" element={<LeaguesPage />} />
          <Route path="/analytics" element={<AnalyticsPage />} />
          <Route path="/picks" element={PUBLIC_DEMO ? <DemoUnavailable /> : <RequireAuth><PicksPage /></RequireAuth>} />
          <Route path="/stats" element={PUBLIC_DEMO ? <DemoUnavailable /> : <RequireAuth><MyStatsPage /></RequireAuth>} />
          <Route path="/admin" element={PUBLIC_DEMO ? <DemoUnavailable /> : <RequireAuth><RequireRole role="admin"><AdminPage /></RequireRole></RequireAuth>} />
          <Route path="/sportradar-preview" element={PUBLIC_DEMO ? <DemoUnavailable /> : <RequireAuth><SportradarPreviewGate><SportradarPreviewPage /></SportradarPreviewGate></RequireAuth>} />
          <Route path="/games/:sport/:id" element={<GameDetailRoute />} />
          <Route path="/games/:id" element={<LegacyGameRoute />} />
          <Route path="/players/:sport/:espnId" element={<PlayerRoute />} />
          <Route path="/teams/:sport/:teamId" element={<TeamRoute />} />
          <Route path="/login" element={PUBLIC_DEMO ? <DemoUnavailable /> : <LoginRoute />} />
          <Route path="/auth/callback" element={PUBLIC_DEMO ? <DemoUnavailable /> : <AuthCallbackPage />} />
          {devRoutes(import.meta.env.DEV)}
          <Route path="*" element={<Navigate to="/scores" replace />} />
        </Routes>
        </Suspense>
      </main>
      {/* Demo has only two tabs; they live in the top bar so phones keep the bottom edge free
          for the browser's own toolbar (iOS Safari's bottom address bar). */}
      {!PUBLIC_DEMO && <BottomTabBar />}
    </div>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <Shell />
    </QueryClientProvider>
  );
}

export default App;
