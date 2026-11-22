import { adminHttp } from './adminClient';

export interface ProviderBudget {
  used: number | null;
  cap: number | null;
  reported: boolean;
}

export interface SportradarTrial {
  trial_ends_on: string | null;
  purge_due_on: string | null;
  purge_state: 'not_set' | 'none' | 'neutral' | 'warn' | 'overdue';
  days_to_purge: number | null;
  stored_count: number;
  oldest_fetched_at: string | null;
  purge_command: string;
}

export interface ProviderRow {
  provider: string;
  provider_label: string;
  enabled: boolean;
  configured: boolean;
  last_success_at: string | null;
  failures_24h: number;
  last_error: string | null;
  budget: ProviderBudget | null;
  jobs_needing_attention: number;
  access_class?: 'public' | 'restricted';
  auth_rejected?: boolean;
  trial?: SportradarTrial | null;
}

export type JobStatus = 'queued' | 'running' | 'failed' | 'exhausted' | 'resumable';

export interface JobRow {
  id: number;
  provider: string;
  provider_label: string;
  job_type: string;
  partition_label: string;
  status: JobStatus;
  attempts: number;
  max_attempts: number;
  cursor_label: string | null;
  last_error: string | null;
  can_retry: boolean;
}

export interface ProvidersResponse {
  generated_at: string;
  providers: ProviderRow[];
  jobs: JobRow[];
}

export interface RetryResult {
  id: number;
  status: string;
}

export const adminProvidersAPI = {
  status: () => adminHttp.get<ProvidersResponse>('/admin/providers'),
  retry: (jobId: number) => adminHttp.post<RetryResult>(`/admin/jobs/${jobId}/retry`),
};
