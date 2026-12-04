import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { components } from '../../api/schema'

/** Data hooks for closure days and provider visibility (S4: RES-POLICY-04, BR-ORG-01). */

export type ClosureDayAdded = components['schemas']['ClosureDayAdded']
export type Visibility = components['schemas']['ProviderVisibilityOut']

const closureKey = (providerId: number) => ['provider', providerId, 'closure-days'] as const
const closurePath = (providerId: number) => `/providers/${providerId}/closure-days`
const visibilityKey = (providerId: number) => ['provider', providerId, 'visibility'] as const
const visibilityPath = (providerId: number) => `/providers/${providerId}/visibility`

/** Today's and later closure days as KST "YYYY-MM-DD" strings, soonest first. */
export function useClosureDays(providerId: number) {
  return useQuery({
    queryKey: closureKey(providerId),
    queryFn: ({ signal }) => api.get<string[]>(closurePath(providerId), { signal }),
  })
}

export function useAddClosureDay(providerId: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (day: string) => api.post<ClosureDayAdded>(closurePath(providerId), { day }),
    onSettled: () => qc.invalidateQueries({ queryKey: closureKey(providerId) }),
  })
}

export function useRemoveClosureDay(providerId: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (day: string) => api.delete<void>(`${closurePath(providerId)}/${day}`),
    onSettled: () => qc.invalidateQueries({ queryKey: closureKey(providerId) }),
  })
}

export function useVisibility(providerId: number) {
  return useQuery({
    queryKey: visibilityKey(providerId),
    queryFn: ({ signal }) => api.get<Visibility>(visibilityPath(providerId), { signal }),
  })
}

export function useSetVisibility(providerId: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (isPublic: boolean) =>
      api.put<Visibility>(visibilityPath(providerId), { is_public: isPublic }),
    onSuccess: (saved) => qc.setQueryData(visibilityKey(providerId), saved),
    onSettled: () => qc.invalidateQueries({ queryKey: visibilityKey(providerId) }),
  })
}

/** Turns a failed request into one sentence for the person. */
export function settingsError(error: unknown, what: string): string {
  if (!(error instanceof ApiError)) {
    return `Couldn't reach the server, so ${what}. Check your connection and try again.`
  }
  if (error.status === 401) return `Your session has ended, so ${what}. Log in again.`
  if (error.status === 403) return `Only a Provider Admin can do this, so ${what}.`
  if (typeof error.detail === 'string') return error.detail
  if (Array.isArray(error.detail)) {
    const msg = (error.detail[0] as { msg?: string } | undefined)?.msg
    if (msg) return msg.replace(/^Value error, /, '')
  }
  return `The server couldn't save this (error ${error.status}), so ${what}.`
}

/** "2026-12-07" -> "Mon, Dec 7, 2026" (a KST calendar date, shown as written). */
export function formatDay(day: string): string {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-US', {
    timeZone: 'UTC',
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  })
}

/** Today's date in Korea as "YYYY-MM-DD". */
export function todayKst(): string {
  return new Date(Date.now() + 9 * 3600_000).toISOString().slice(0, 10)
}
