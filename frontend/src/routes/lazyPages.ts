import { lazy } from 'react';

// Code-split heavy pages. The preload fns share the same dynamic import so a hover warms the chunk.
export const preloadPlayerPage = () => import('../pages/PlayerPage');
export const preloadTeamPage = () => import('../pages/TeamPage');
export const preloadGameDetail = () => import('../pages/GameDetail');
const preloadMyStats = () => import('../pages/MyStatsPage');
const preloadPicks = () => import('../pages/PicksPage');
const preloadAnalytics = () => import('../pages/AnalyticsPage');
const preloadAdminPage = () => import('../pages/AdminPage');
const preloadSportradarPreview = () => import('../pages/SportradarPreviewPage');

export const PlayerPage = lazy(() => preloadPlayerPage().then((m) => ({ default: m.PlayerPage })));
export const TeamPage = lazy(() => preloadTeamPage().then((m) => ({ default: m.TeamPage })));
export const GameDetail = lazy(() => preloadGameDetail().then((m) => ({ default: m.GameDetail })));
export const MyStatsPage = lazy(() => preloadMyStats().then((m) => ({ default: m.MyStatsPage })));
export const PicksPage = lazy(() => preloadPicks().then((m) => ({ default: m.PicksPage })));
export const AnalyticsPage = lazy(() => preloadAnalytics().then((m) => ({ default: m.AnalyticsPage })));
export const AdminPage = lazy(() => preloadAdminPage().then((m) => ({ default: m.AdminPage })));

export const SportradarPreviewPage = lazy(() =>
  preloadSportradarPreview().then((m) => ({ default: m.SportradarPreviewPage })),
);
