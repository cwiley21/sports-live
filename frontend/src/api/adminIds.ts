import { adminHttp } from './adminClient';

export interface LinkListItem {
  id: number;
  entity_type: string;
  provider: string;
  provider_label: string;
  provider_key: string;
  sport: string | null;
  name: string | null;
  team: string | null;
  position: string | null;
  birth_date: string | null;
  status: string;
  candidate_count: number;
  has_unreviewed_conflict: boolean;
}

export interface LinkListResponse {
  total: number;
  page: number;
  page_size: number;
  items: LinkListItem[];
}

export interface LinkIdPair {
  label: string;
  value: string;
}

export interface ProviderRecord {
  name: string | null;
  team: string | null;
  position: string | null;
  birth_date: string | null;
  ids: LinkIdPair[];
}

export interface Candidate {
  /** The id part of `espn:<id>` / `canon:<id>` as a string; null when the key is malformed. */
  internal_id: string | null;
  internal_key: string;
  name: string | null;
  team: string | null;
  position: string | null;
  birth_date: string | null;
  ids: LinkIdPair[];
  matched_on: string[] | string | null;
}

export interface ConflictInfo {
  manual_internal_id: string | null;
  manual_internal_name: string | null;
  manual_status: string | null;
  decided_by: string | null;
  decided_at: string | null;
  changed_fields: string[] | null;
  reviewed: boolean;
}

export interface LinkDetail {
  id: number;
  entity_type: string;
  provider: string;
  provider_label: string;
  provider_key: string;
  sport: string | null;
  status: string;
  can_create_new: boolean;
  provider_record: ProviderRecord;
  candidates: Candidate[];
  conflict: ConflictInfo | null;
}

export interface LinkListParams {
  provider?: string;
  sport?: string;
  entity_type?: string;
  conflicts_only?: boolean;
  page?: number;
}

export interface LinkDecisionResult {
  id: number;
  status?: string;
  internal_key?: string;
  conflict_reviewed?: boolean;
}

function clean(params: LinkListParams): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (params.provider) out.provider = params.provider;
  if (params.sport) out.sport = params.sport;
  if (params.entity_type) out.entity_type = params.entity_type;
  if (params.conflicts_only) out.conflicts_only = true;
  out.page = params.page && params.page > 0 ? params.page : 1;
  return out;
}

export const adminIdsAPI = {
  list: (params: LinkListParams) =>
    adminHttp.get<LinkListResponse>('/admin/links', clean(params)),
  get: (id: number) => adminHttp.get<LinkDetail>(`/admin/links/${id}`),
  confirm: (id: number, candidate_internal_key: string) =>
    adminHttp.post<LinkDecisionResult>(`/admin/links/${id}/confirm`, { candidate_internal_key }),
  reject: (id: number) => adminHttp.post<LinkDecisionResult>(`/admin/links/${id}/reject`),
  create: (id: number) => adminHttp.post<LinkDecisionResult>(`/admin/links/${id}/create`),
  reviewConflict: (id: number) =>
    adminHttp.post<LinkDecisionResult>(`/admin/links/${id}/review-conflict`),
};
