import { api } from './client';

// Public standings and bracket routes (phase 18). Mirrors src/data/standings_models.py exactly.
const BASE = '/standings';

export type StandingsSport = 'nfl' | 'nba' | 'mlb';
export type StandingsPhase = 'in_season' | 'postseason' | 'offseason';

export interface StandingsTeam {
  team_id: string;
  abbreviation: string;
  name: string;
  short_name: string;
  logo: string | null;
  seed: number | null;
  wins: number;
  losses: number;
  ties: number;
  win_pct: number;
  games_behind: number;
  home: string | null;
  away: string | null;
  diff: number | null;
  streak: string | null;
  last_ten: string | null;
  clincher: 'x' | 'y' | 'e' | 'star' | null;
  zone: 'seed' | 'play_in' | 'out' | null;
}

export interface StandingsDivision {
  name: string;
  abbreviation: string | null;
  teams: StandingsTeam[];
}

export interface StandingsConference {
  name: string;
  abbreviation: string | null;
  divisions: StandingsDivision[];
  seeded: StandingsTeam[];
  cut_line_after: number;
  play_in: [number, number] | null;
}

export interface StandingsResponse {
  sport: StandingsSport;
  season: number;
  phase: StandingsPhase;
  chip: string;
  diff_label: 'point' | 'run';
  has_last_ten: boolean;
  conferences: StandingsConference[];
  updated_at: string;
  is_stale: boolean;
  regular_season_available: boolean;
}

/** Standings body plus the X-Live-Source provenance header ('db' when built from our database). */
export type StandingsResult = StandingsResponse & { liveSource: string | null };

export interface BracketTeam {
  team_id: string;
  abbreviation: string;
  logo: string | null;
  seed: number | null;
  score: number | null;
  winner: boolean;
}

export type BracketMatchupStatus =
  | 'scheduled'
  | 'in_progress'
  | 'final'
  | 'series_in_progress'
  | 'series_final';

export interface BracketMatchup {
  id: string;
  teams: BracketTeam[];
  status: BracketMatchupStatus;
  status_text: string;
  start_time: string | null;
}

export interface BracketGroup {
  label: string | null;
  matchups: BracketMatchup[];
}

export interface BracketRound {
  name: string;
  order: number;
  groups: BracketGroup[];
}

export interface BracketResponse {
  sport: StandingsSport;
  season: number;
  phase: StandingsPhase;
  chip: string;
  rounds: BracketRound[];
  play_in: BracketMatchup[];
  champion_team_id: string | null;
  updated_at: string;
  is_stale: boolean;
}

export const standingsAPI = {
  defaultSport: () =>
    api.get<{ sport: StandingsSport }>(`${BASE}/default-sport`).then((r) => r.data),
  standings: (sport: StandingsSport, season?: number) =>
    api
      .get<StandingsResponse>(`${BASE}/${sport}`, { params: season ? { season } : undefined })
      .then((r): StandingsResult => ({
        ...r.data,
        liveSource: (r.headers?.['x-live-source'] as string | undefined) ?? null,
      })),
  bracket: (sport: StandingsSport, season?: number) =>
    api
      .get<BracketResponse>(`${BASE}/${sport}/bracket`, { params: season ? { season } : undefined })
      .then((r) => r.data),
};
