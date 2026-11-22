import { adminHttp } from './adminClient';

export type RoleName = 'admin' | 'analyst';

export interface RoleEntry {
  role: string;
  source: string;
  set_by_username: string | null;
  set_at: string | null;
}

export interface AdminUser {
  id: number;
  username: string;
  email: string | null;
  display_name: string | null;
  is_active: boolean;
  is_self: boolean;
  is_last_active_admin: boolean;
  roles: RoleEntry[];
}

export interface RoleChange {
  at: string;
  user_username: string;
  change: 'granted_admin' | 'removed_admin' | 'granted_analyst' | 'removed_analyst';
  actor_username: string | null;
  source: string;
}

export interface RolesOverview {
  active_admin_count: number;
  changes: RoleChange[];
}

export const adminRolesAPI = {
  overview: () => adminHttp.get<RolesOverview>('/admin/roles'),
  find: (query: string) =>
    adminHttp.get<{ users: AdminUser[] }>('/admin/roles/users', { query }),
  grant: (user_id: number, role: RoleName) =>
    adminHttp.post<{ user: AdminUser }>('/admin/roles/grant', { user_id, role }),
  revoke: (user_id: number, role: RoleName) =>
    adminHttp.post<{ user: AdminUser }>('/admin/roles/revoke', { user_id, role }),
};
