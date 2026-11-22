import type { ReactNode } from 'react';
import { PageSkeleton } from '../PageSkeleton';
import { AdminForbidden } from '../admin/AdminForbidden';
import { useAppStore } from '../../store/appStore';

export function RequireRole({ role, children }: { role: string; children: ReactNode }) {
  const authStatus = useAppStore((s) => s.authStatus);
  const roles = useAppStore((s) => s.user?.roles);

  if (authStatus === 'unknown') return <PageSkeleton />;
  if (authStatus === 'guest') return null;
  if (!roles || !roles.includes(role)) return <AdminForbidden />;
  return <>{children}</>;
}
