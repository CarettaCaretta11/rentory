import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { components } from '../../api/schema'
import { withReauth } from '../auth/reauth'

/** Data hooks for closure days, provider visibility (S4: RES-POLICY-04, BR-ORG-01) and the
 * staff two-factor requirement (S6: BR-ORG-02). */

export type ClosureDayAdded = components['schemas']['ClosureDayAdded']
export type Visibility = components['schemas']['ProviderVisibilityOut']

/** GET/PUT /providers/{id}/two-factor (S6). `staff_without_two_factor`: names of the staff who
 * have no two-factor authentication, i.e. who are blocked while it is required. */
export type TwoFactorPolicy = { require: boolean; staff_without_two_factor: string[] }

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

const twoFactorKey = (providerId: number) => ['provider', providerId, 'two-factor'] as const
const twoFactorPath = (providerId: number) => `/providers/${providerId}/two-factor`

/** Only the Provider Admin may read this: pass `enabled` false for anyone else. */
export function useTwoFactorPolicy(providerId: number, enabled: boolean) {
  return useQuery({
    queryKey: twoFactorKey(providerId),
    queryFn: ({ signal }) => api.get<TwoFactorPolicy>(twoFactorPath(providerId), { signal }),
    enabled,
  })
}

/** Switching it needs the password again (and the app code if the admin has two-factor on). */
export function useSetTwoFactorPolicy(providerId: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (require: boolean) =>
      withReauth('provider.require_totp', providerId, () =>
        api.put<TwoFactorPolicy>(twoFactorPath(providerId), { require }),
      ),
    onSuccess: (saved) => qc.setQueryData(twoFactorKey(providerId), saved),
    onSettled: () => qc.invalidateQueries({ queryKey: twoFactorKey(providerId) }),
  })
}

/** The provider requires two-factor authentication for its staff and this account has none (S6). */
export function isTwoFactorRequired(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 403 &&
    typeof error.detail === 'string' &&
    error.detail.includes('requires two-factor authentication')
  )
}
