import { useEffect } from 'react';

const APP_NAME = 'Sports Live';

/** Sets the tab title to "<title> · Sports Live" (or just the app name when title is empty). */
export function useDocumentTitle(title: string | null | undefined) {
  useEffect(() => {
    document.title = title ? `${title} · ${APP_NAME}` : APP_NAME;
  }, [title]);
}

const STATIC_TITLES: [prefix: string, title: string][] = [
  ['/scores', 'Scores'],
  ['/leagues', 'Leagues'],
  ['/picks', 'Picks'],
  ['/stats', 'My Stats'],
  ['/admin', 'Admin'],
  ['/sportradar-preview', 'Sportradar Preview'],
  ['/login', 'Sign in'],
  ['/players/', 'Player'],
  ['/teams/', 'Team'],
];

/** Title for routes that don't set a more specific one. Game pages set their own (matchup). */
export function routeTitle(pathname: string): string | null | undefined {
  if (pathname.startsWith('/games/')) return undefined;
  return STATIC_TITLES.find(([prefix]) => pathname.startsWith(prefix))?.[1] ?? null;
}
