import type { ReactNode } from 'react';
import { PageSkeleton } from '../PageSkeleton';
import { useAppStore } from '../../store/appStore';
import { SportradarForbidden } from './SportradarForbidden';

/** Client-side convenience gate; the server gate is authoritative. */
export function SportradarPreviewGate({ children }: { children: ReactNode }) {
  const authStatus = useAppStore((s) => s.authStatus);
  const roles = useAppStore((s) => s.user?.roles);

  if (authStatus === 'unknown') return <PageSkeleton />;
  if (authStatus === 'guest') return null;
  if (!roles || !(roles.includes('analyst') || roles.includes('admin'))) {
    return <SportradarForbidden />;
  }
  return <>{children}</>;
}
