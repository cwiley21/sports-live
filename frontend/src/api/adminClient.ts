import type { AxiosError } from 'axios';
import { apiClient, authAPI } from './client';
import { useAppStore } from '../store/appStore';

const CSRF_HEADERS = { 'X-Requested-With': 'nfl-live' };
const REFRESH_MIN_INTERVAL_MS = 5000;
let lastRefreshAt = 0;

/** On a 403, re-read /auth/me so a revoked role moves the viewer out of admin and Lab views. */
export async function refreshRolesOnForbidden(err: unknown): Promise<void> {
  const status = (err as AxiosError | undefined)?.response?.status;
  if (status !== 403) return;
  const now = Date.now();
  if (now - lastRefreshAt < REFRESH_MIN_INTERVAL_MS) return;
  lastRefreshAt = now;
  try {
    const me = await authAPI.getMe();
    useAppStore.getState().setUser(me);
  } catch {
    /* 401 is handled by the axios interceptor */
  }
}

async function request<T>(
  method: 'GET' | 'POST',
  url: string,
  params?: Record<string, unknown>,
  body?: unknown,
): Promise<T> {
  try {
    const res = await apiClient.request<T>({
      method,
      url,
      params,
      data: body,
      headers: CSRF_HEADERS,
    });
    return res.data;
  } catch (err) {
    await refreshRolesOnForbidden(err);
    throw err;
  }
}

export const adminHttp = {
  get: <T>(url: string, params?: Record<string, unknown>) =>
    request<T>('GET', url, params),
  post: <T>(url: string, body?: unknown) =>
    request<T>('POST', url, undefined, body ?? {}),
};

export function adminErrorCode(err: unknown): string | null {
  const v = (err as AxiosError<{ error?: unknown }> | undefined)?.response?.data?.error;
  return typeof v === 'string' ? v : null;
}

export function adminStatus(err: unknown): number | null {
  const s = (err as AxiosError | undefined)?.response?.status;
  return typeof s === 'number' ? s : null;
}
