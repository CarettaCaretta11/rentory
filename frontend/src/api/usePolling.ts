import { useQuery, type QueryKey } from '@tanstack/react-query'
import { api } from './client'

/**
 * Poll an endpoint every 30 s while the tab is visible and online (INT-COMM-06).
 * TanStack Query already pauses when the tab is hidden and refetches on focus/reconnect.
 * Requests are marked as background so they don't keep the session alive (SEC-POLICY-13).
 */
export function usePolling<T>(key: QueryKey, path: string) {
  return useQuery({
    queryKey: key,
    queryFn: ({ signal }) => api.get<T>(path, { background: true, signal }),
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
  })
}
