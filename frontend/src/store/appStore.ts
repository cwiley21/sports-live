import { create } from 'zustand';
import type { SportId } from '../config/sports';

export type ThemePref = 'system' | 'light' | 'dark';

export const THEME_STORAGE_KEY = 'themePref';

function readThemePref(): ThemePref {
  try {
    const v = localStorage.getItem(THEME_STORAGE_KEY);
    if (v === 'light' || v === 'dark' || v === 'system') return v;
  } catch {
    /* ignore */
  }
  return 'system';
}

export interface AuthUser {
  user_id: number;
  username: string;
  email: string;
  display_name?: string;
  avatar_url?: string;
  oauth_provider?: string;
  roles?: string[];
}

export type AuthStatus = 'unknown' | 'authenticated' | 'guest';

export interface AppState {
  // Auth state
  user: AuthUser | null;
  isAuthenticated: boolean;
  authStatus: AuthStatus;
  sessionExpired: boolean;
  markSessionExpired: () => void;
  clearSessionExpired: () => void;
  setDisplayName: (name: string) => void;
  isLoading: boolean;
  error: string | null;

  // Auth actions
  setUser: (user: AuthUser | null) => void;
  setIsLoading: (loading: boolean) => void;
  setError: (error: string | null) => void;
  logout: () => void;

  // UI state
  selectedGameId: string | null;
  setSelectedGameId: (gameId: string | null) => void;
  themePref: ThemePref;
  setThemePref: (pref: ThemePref) => void;
  sport: SportId | null;
  setSport: (sport: SportId) => void;
}

export const useAppStore = create<AppState>((set) => ({
  // Initial state
  user: null,
  isAuthenticated: false,
  authStatus: 'unknown',
  sessionExpired: false,
  isLoading: false,
  error: null,
  selectedGameId: null,
  themePref: readThemePref(),
  sport: null,

  // Auth actions
  setUser: (user) =>
    set((s) => ({
      user,
      isAuthenticated: !!user,
      authStatus: user ? 'authenticated' : 'guest',
      sessionExpired: user ? false : s.sessionExpired,
      error: null,
    })),
  setIsLoading: (isLoading) => set({ isLoading }),
  setError: (error) => set({ error }),
  logout: () => set({ user: null, isAuthenticated: false, authStatus: 'guest', selectedGameId: null }),
  markSessionExpired: () => set({ sessionExpired: true }),
  clearSessionExpired: () => set({ sessionExpired: false }),
  setDisplayName: (name) => set((s) => (s.user ? { user: { ...s.user, display_name: name } } : {})),

  // UI actions
  setSelectedGameId: (selectedGameId) => set({ selectedGameId }),
  // Only themePref is persisted, as a plain string so the pre-paint script can read it.
  setThemePref: (themePref) => {
    try {
      localStorage.setItem(THEME_STORAGE_KEY, themePref);
    } catch {
      /* ignore */
    }
    set({ themePref });
  },
  setSport: (sport) => set({ sport }),
}));
