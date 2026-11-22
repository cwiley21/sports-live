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
