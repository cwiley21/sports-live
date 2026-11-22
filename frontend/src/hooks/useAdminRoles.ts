import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { adminRolesAPI, type RoleName, type RolesOverview } from '../api/adminRoles';
import { useAppStore } from '../store/appStore';

export const ADMIN_ROLES_KEY = ['admin', 'roles'] as const;

export function useRolesOverview() {
  const isAdmin = useAppStore(
    (s) => s.authStatus === 'authenticated' && !!s.user?.roles?.includes('admin'),
  );
  return useQuery<RolesOverview>({
    queryKey: [...ADMIN_ROLES_KEY, 'overview'],
    queryFn: () => adminRolesAPI.overview(),
    enabled: isAdmin,
    refetchOnWindowFocus: false,
    staleTime: 30_000,
  });
}

/** The finder is an explicit submit, not a live search. */
export function useFindUser() {
  return useMutation({ mutationFn: (query: string) => adminRolesAPI.find(query) });
}

export function useGrantRole() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { userId: number; role: RoleName }) =>
      adminRolesAPI.grant(v.userId, v.role),
    onSuccess: () => qc.invalidateQueries({ queryKey: ADMIN_ROLES_KEY }),
  });
}

export function useRevokeRole() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { userId: number; role: RoleName }) =>
      adminRolesAPI.revoke(v.userId, v.role),
    onSuccess: () => qc.invalidateQueries({ queryKey: ADMIN_ROLES_KEY }),
  });
}
