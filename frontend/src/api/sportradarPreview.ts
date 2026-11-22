import { api } from './client';

export interface PreviewParams {
  period_key?: string;
  entity_type?: 'team' | 'player';
  metric_key?: string;
  q?: string;
  limit?: number;
  offset?: number;
}

export interface SeasonOption {
  period_key: string;
  label: string;
  season_type: string;
}

export interface MetricOption {
  metric_key: string;
  label: string;
  unit: string;
  sample_unit: string;
  entity_type: 'team' | 'player';
}

export interface PreviewRow {
  entity_key: string;
  entity_type: 'team' | 'player';
  entity_name: string;
  team_alias: string | null;
  metric_key: string;
  unit: string;
  value: number;
  league_avg: number | null;
  sample_size: number | null;
  sample_unit: string;
  period_key: string;
  fetched_at: string;
  calc_version: string;
  is_stale: boolean;
  teams_stored: number;
  below_min_sample: boolean;
  min_sample: number;
}

export interface PreviewAdminNotes {
  unlinked_count: number;
  key_rejected: boolean;
  provider_enabled: boolean;
}

export interface PreviewResponse {
  season_options: SeasonOption[];
  metric_options: MetricOption[];
  applied: {
    period_key: string | null;
    entity_type: 'team' | 'player';
    metric_key: string | null;
  };
  rows: PreviewRow[];
  total: number;
  /** Omitted entirely by the server for analysts. */
  admin_notes?: PreviewAdminNotes;
}

export const sportradarPreviewAPI = {
  list: async (params: PreviewParams): Promise<PreviewResponse> => {
    const response = await api.get<PreviewResponse>('/sportradar/preview', { params });
    return response.data;
  },
};
