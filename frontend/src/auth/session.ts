import { useEffect } from 'react';
import { authAPI, setUnauthorizedHandler } from '../api/client';
import { PUBLIC_DEMO } from '../config/demo';
import { queryClient } from '../config/queryClient';
import { labScopeOf } from '../hooks/useLab';
import { useAppStore } from '../store/appStore';
import { useSlipStore } from '../store/slipStore';

/** Drop every piece of user-scoped client state (query cache and slip contents). */
export function clearUserState() {
  queryClient.clear();
  useSlipStore.getState().clearAll();
}

// Lab keys already carry the scope, so a role change reads fresh data; this drops the old
// scope's cached runs at once, wherever the change is noticed (Lab tab, /admin or elsewhere).
useAppStore.subscribe((s, prev) => {
  if (labScopeOf(s) !== labScopeOf(prev)) queryClient.removeQueries({ queryKey: ['lab'] });
});

let bootstrapPromise: Promise<void> | null = null;

const BOOTSTRAP_RETRY_DELAYS_MS = [2000, 5000, 15000, 30000];

function isUnauthorized(err: unknown): boolean {
  return (err as { response?: { status?: number } })?.response?.status === 401;
}

/**
 * A result only applies while the status is still 'unknown'. Once sign-in, sign-out or session
 * expiry has decided it, a response that was already in flight must not overwrite that.
 */
function bootstrapStillNeeded(): boolean {
  return useAppStore.getState().authStatus === 'unknown';
}

/** Only a 401 means signed out. On an outage the session may be fine, so stay 'unknown' and retry. */
async function resolveSession(): Promise<void> {
  for (let attempt = 0; bootstrapStillNeeded(); attempt += 1) {
    try {
      const me = await authAPI.getMe();
      if (bootstrapStillNeeded()) useAppStore.getState().setUser(me);
      return;
    } catch (err) {
      if (isUnauthorized(err)) {
        if (bootstrapStillNeeded()) useAppStore.getState().setUser(null);
        return;
      }
    }
    const delay = BOOTSTRAP_RETRY_DELAYS_MS[Math.min(attempt, BOOTSTRAP_RETRY_DELAYS_MS.length - 1)];
    await new Promise((resolve) => setTimeout(resolve, delay));
  }
}

/** Hydrate the session from the httpOnly cookie via GET /auth/me. */
export function bootstrapSession(): Promise<void> {
  if (PUBLIC_DEMO) {
    // Public demo: no sign-in, so skip GET /auth/me and become a guest immediately.
    useAppStore.getState().setUser(null);
    return Promise.resolve();
  }
  if (bootstrapPromise) return bootstrapPromise;
  try {
    localStorage.removeItem('access_token'); // legacy cleanup
  } catch {
    /* ignore */
  }
  useAppStore.getState().clearSessionExpired();
  bootstrapPromise = resolveSession().finally(() => {
    bootstrapPromise = null;
  });
  return bootstrapPromise;
}

/**
 * Returns false if the server did not confirm the logout. The cookie is httpOnly, so the session
 * is still live: the user stays signed in here and the caller must say the sign-out failed.
 */
export async function signOut(): Promise<boolean> {
  try {
    await authAPI.logout();
  } catch {
    return false;
  }
  useAppStore.getState().clearSessionExpired();
  useAppStore.getState().logout();
  clearUserState();
  return true;
}

export function handleSessionExpired() {
  useAppStore.getState().markSessionExpired();
  useAppStore.getState().logout();
  clearUserState();
}

export const useIsAuthed = () => useAppStore((s) => s.authStatus === 'authenticated');

export function useSessionBootstrap() {
  useEffect(() => {
    setUnauthorizedHandler(handleSessionExpired);
    if (useAppStore.getState().authStatus === 'unknown') {
      void bootstrapSession();
    }
    return () => setUnauthorizedHandler(null);
  }, []);
}
