import type { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { PageSkeleton } from '../PageSkeleton';
import { useAppStore } from '../../store/appStore';

export function RequireAuth({ children }: { children: ReactNode }) {
  const authStatus = useAppStore((s) => s.authStatus);
  const sessionExpired = useAppStore((s) => s.sessionExpired);
  const location = useLocation();

  if (authStatus === 'unknown') return <PageSkeleton />;
  if (authStatus === 'guest') {
    return (
      <Navigate
        to="/login"
        replace
        state={{
          from: location.pathname + location.search,
          reason: sessionExpired ? 'expired' : undefined,
        }}
      />
    );
  }
  return <>{children}</>;
}
