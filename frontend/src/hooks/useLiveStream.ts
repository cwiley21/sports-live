import { useEffect, useState } from 'react';
import { useQueryClient, type QueryKey } from '@tanstack/react-query';
import { API_BASE_URL } from '../api/client';

const MIN_BACKOFF_MS = 2_000;
const MAX_BACKOFF_MS = 60_000;

/**
 * Subscribes to an SSE endpoint and writes each `eventName` payload into the React Query cache.
 * Pass url=null to stay closed. Returns `healthy` (true while the stream is delivering data) so
 * callers can disable polling; when false, polling takes over automatically.
 * `onHealthyChange` mirrors the flag for callers that need it before this hook runs.
 * Server `upstream_error` events are ignored (last data is kept); `end` closes the stream.
 */
export function useLiveStream<T = unknown>(
  url: string | null,
  queryKey: QueryKey,
  eventName: string,
  onHealthyChange?: (healthy: boolean) => void,
): boolean {
  const queryClient = useQueryClient();
  const [healthy, setHealthyState] = useState(false);
  const keyStr = JSON.stringify(queryKey);

  useEffect(() => {
    const setHealthy = (v: boolean) => {
      setHealthyState(v);
      onHealthyChange?.(v);
    };
    if (!url) {
      setHealthy(false);
      return;
    }
    const key = JSON.parse(keyStr) as QueryKey;
    let es: EventSource | null = null;
    let timer: number | undefined;
    let backoff = MIN_BACKOFF_MS;
    let cancelled = false;

    const open = () => {
      if (cancelled) return;
      es = new EventSource(`${API_BASE_URL}${url}`);

      es.addEventListener(eventName, (ev) => {
        try {
          queryClient.setQueryData<T>(key, JSON.parse((ev as MessageEvent).data));
          backoff = MIN_BACKOFF_MS;
          setHealthy(true);
        } catch {
          /* malformed payload: keep last data */
        }
      });
      es.addEventListener('end', () => {
        es?.close();
        es = null;
        setHealthy(false);
      });
      es.addEventListener('upstream_error', () => {
        /* ESPN hiccup server-side; keep last data */
      });
      es.onerror = () => {
        setHealthy(false);
        // CONNECTING means the browser is auto-retrying; polling covers the gap.
        if (es && es.readyState === EventSource.CLOSED) {
          es.close();
          es = null;
          if (!cancelled) {
            timer = window.setTimeout(open, backoff);
            backoff = Math.min(backoff * 2, MAX_BACKOFF_MS);
          }
        }
      };
    };

    open();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
      es?.close();
      es = null;
      setHealthy(false);
    };
    // onHealthyChange is a state setter in callers; intentionally excluded.
  }, [url, keyStr, eventName, queryClient]);

  return healthy;
}
