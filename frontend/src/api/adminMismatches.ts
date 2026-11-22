import { adminHttp } from './adminClient';

export type MismatchStatus = 'open' | 'acknowledged' | 'dismissed';
export type MismatchFilter = MismatchStatus | 'all';

export interface FinalScore {
  home_score: number | null;
  away_score: number | null;
}

export interface MismatchItem {
  id: number;
  sport: string;
  espn_game_id: string;
  home: string | null;
  away: string | null;
  detected_at: string;
  espn_final: FinalScore;
  other_final: FinalScore;
  other_provider: string;
  other_provider_label: string;
  mismatch_status: MismatchStatus;
  updated_by: string | null;
  updated_at: string | null;
}

export interface MismatchListResponse {
  has_any_comparison: boolean;
  items: MismatchItem[];
}

export const adminMismatchesAPI = {
  list: (status: MismatchFilter) =>
    adminHttp.get<MismatchListResponse>('/admin/mismatches', { status }),
  setStatus: (id: number, status: MismatchStatus) =>
    adminHttp.post<MismatchItem>(`/admin/mismatches/${id}/status`, { status }),
};
