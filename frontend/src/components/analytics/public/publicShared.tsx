import type { Team } from '../../../api/client';
import { TeamLogo } from '../../TeamLogo';

/** The display fields of a team that the public views need (NFL and NBA team rows both fit). */
export interface TeamDisplay {
  name: string;
  logo: string | null;
  logo_dark: string | null;
}

export function toTeam(abbr: string | null, score: number | null, info: TeamDisplay | undefined): Team {
  return {
    id: null,
    name: info?.name ?? null,
    abbreviation: abbr,
    score: score ?? 0,
    logo: info?.logo ?? null,
    logoDark: info?.logo_dark ?? null,
  };
}

export function Side({ abbr, info, size }: { abbr: string | null; info: TeamDisplay | undefined; size: number }) {
  return (
    <span className="analytics-matchup__team">
      <TeamLogo logo={info?.logo} logoDark={info?.logo_dark} abbreviation={abbr} size={size} />
      <span>{abbr ?? '?'}</span>
    </span>
  );
}

/**
 * The page owns `section`; a view that rewrites its own keys must carry it over, or the page puts it
 * back and the two effects replace the URL in a loop (Safari throws after 100 replaceState calls).
 */
export function withSection(want: Record<string, string>, params: URLSearchParams): Record<string, string> {
  const section = params.get('section');
  return section ? { ...want, section } : want;
}

/** Order-insensitive comparison, so a key written by another effect at a different position still matches. */
export function sameParams(want: Record<string, string>, params: URLSearchParams): boolean {
  const a = new URLSearchParams(want);
  const b = new URLSearchParams(params);
  a.sort();
  b.sort();
  return a.toString() === b.toString();
}
