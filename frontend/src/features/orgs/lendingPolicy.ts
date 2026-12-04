import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { components } from '../../api/schema'

export type PolicyVersion = components['schemas']['LendingPolicyVersionOut']
type PolicyUpdate = components['schemas']['LendingPolicyUpdate']
type PolicyConflict = components['schemas']['LendingPolicyConflictDetail']

const HOUR_FIELDS = [
  'max_period_minutes',
  'min_lead_minutes',
  'advance_limit_minutes',
  'extension_minutes',
  'extension_total_minutes',
] as const
const COUNT_FIELDS = ['max_quantity_per_reservation', 'max_active_reservations_per_org'] as const
type HourField = (typeof HOUR_FIELDS)[number]
type CountField = (typeof COUNT_FIELDS)[number]

export type PolicyField =
  HourField | CountField | 'operating_weekdays' | 'opening_time' | 'closing_time'

/** What the inputs hold: hours and counts as typed, times as 'HH:MM' (KST). */
export type PolicyForm = Record<HourField | CountField, string> & {
  operating_weekdays: number[]
  opening_time: string
  closing_time: string
}

export type PolicyErrors = Partial<Record<PolicyField, string>>

/** Form order. Same names as the API, so server errors land on the right field. */
export const POLICY_FIELDS: readonly PolicyField[] = [
  'max_period_minutes',
  'min_lead_minutes',
  'advance_limit_minutes',
  'max_quantity_per_reservation',
  'max_active_reservations_per_org',
  'operating_weekdays',
  'opening_time',
  'closing_time',
  'extension_minutes',
  'extension_total_minutes',
]

export const FIELD_LABEL: Record<PolicyField, string> = {
  max_period_minutes: 'Maximum initial period',
  min_lead_minutes: 'Minimum lead time',
  advance_limit_minutes: 'Advance-reservation limit',
  max_quantity_per_reservation: 'Quantity per reservation',
  max_active_reservations_per_org: 'Active reservations per borrower organization',
  operating_weekdays: 'Operating days',
  opening_time: 'Opening time',
  closing_time: 'Closing time',
  extension_minutes: 'Additional extension period',
  extension_total_minutes: 'Total period with extension',
}

export const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'] as const
export const WEEKDAY_NAMES = [
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
  'Sunday',
] as const

/** 00:00, 00:30 … 23:30: the only times BR-RES-01 allows. */
export const HALF_HOURS = Array.from({ length: 48 }, (_, i) =>
  [Math.floor(i / 2), (i % 2) * 30].map((n) => String(n).padStart(2, '0')).join(':'),
)

// Same ceilings as the backend; BR-RES-08 itself sets no upper limit.
const MAX_HOURS = 876_000
const MAX_COUNT = 2_147_483_647

const isHourField = (f: PolicyField): f is HourField =>
  (HOUR_FIELDS as readonly string[]).includes(f)

export function toForm(v: PolicyVersion): PolicyForm {
  return {
    max_period_minutes: String(v.max_period_minutes / 60),
    min_lead_minutes: String(v.min_lead_minutes / 60),
    advance_limit_minutes: String(v.advance_limit_minutes / 60),
    extension_minutes: String(v.extension_minutes / 60),
    extension_total_minutes: String(v.extension_total_minutes / 60),
    max_quantity_per_reservation: String(v.max_quantity_per_reservation),
    max_active_reservations_per_org: String(v.max_active_reservations_per_org),
    operating_weekdays: [...v.operating_weekdays].sort((a, b) => a - b),
    opening_time: v.opening_time.slice(0, 5),
    closing_time: v.closing_time.slice(0, 5),
  }
}

/** Only call on a form without errors. */
export function toRequest(f: PolicyForm, baseVersion: number): PolicyUpdate {
  const minutes = (field: HourField) => Math.round(Number(f[field]) * 60)
  return {
    max_period_minutes: minutes('max_period_minutes'),
    min_lead_minutes: minutes('min_lead_minutes'),
    advance_limit_minutes: minutes('advance_limit_minutes'),
    extension_minutes: minutes('extension_minutes'),
    extension_total_minutes: minutes('extension_total_minutes'),
    max_quantity_per_reservation: Number(f.max_quantity_per_reservation),
    max_active_reservations_per_org: Number(f.max_active_reservations_per_org),
    operating_weekdays: [...f.operating_weekdays].sort((a, b) => a - b),
    opening_time: f.opening_time,
    closing_time: f.closing_time,
    base_version: baseVersion,
  }
}

const hoursOf = (s: string) => (s.trim() === '' ? NaN : Number(s))

/** True when both describe the same policy ("168" and "168.0" are the same value). */
export function samePolicy(a: PolicyForm, b: PolicyForm): boolean {
  const norm = (f: PolicyForm) =>
    POLICY_FIELDS.map((field) => {
      const value = f[field]
      if (Array.isArray(value)) return [...value].sort((a, b) => a - b).join(',')
      const n = hoursOf(value)
      return Number.isFinite(n) ? String(n) : value.trim()
    }).join('|')
  return norm(a) === norm(b)
}

/** BR-RES-08, worded exactly like the backend (app/orgs/schemas.py LendingPolicyUpdate). */
export function validatePolicy(f: PolicyForm): PolicyErrors {
  const errors: PolicyErrors = {}
  const hours: Partial<Record<HourField, number>> = {}

  for (const field of HOUR_FIELDS) {
    const h = hoursOf(f[field])
    if (!Number.isFinite(h) || h <= 0 || !Number.isInteger(h * 2)) {
      errors[field] = 'Enter a positive number of hours in 30-minute steps, e.g. 1.5.'
    } else if (h > MAX_HOURS) {
      errors[field] = `Enter at most ${MAX_HOURS.toLocaleString('en-US')} hours.`
    } else {
      hours[field] = h
    }
  }
  if (hours.min_lead_minutes !== undefined && hours.min_lead_minutes < 1) {
    errors.min_lead_minutes = 'The minimum lead time must be at least 1 hour.'
    delete hours.min_lead_minutes
  }
  if (
    hours.advance_limit_minutes !== undefined &&
    hours.min_lead_minutes !== undefined &&
    hours.advance_limit_minutes < hours.min_lead_minutes
  ) {
    errors.advance_limit_minutes =
      'The advance-reservation limit must be at least the minimum lead time.'
  }
  if (
    hours.extension_total_minutes !== undefined &&
    hours.max_period_minutes !== undefined &&
    hours.extension_total_minutes <= hours.max_period_minutes
  ) {
    errors.extension_total_minutes =
      'The total period with extension must be longer than the maximum initial period.'
  }

  for (const field of COUNT_FIELDS) {
    const raw = f[field].trim()
    if (!/^\d+$/.test(raw) || Number(raw) < 1) {
      errors[field] = 'Enter a whole number of at least 1.'
    } else if (Number(raw) > MAX_COUNT) {
      errors[field] = `Enter at most ${MAX_COUNT.toLocaleString('en-US')}.`
    }
  }

  if (f.operating_weekdays.length === 0) {
    errors.operating_weekdays = 'Pick at least one operating day.'
  }
  // 'HH:MM' strings compare in time order.
  if (f.closing_time <= f.opening_time) {
    errors.closing_time = 'Closing must be later than opening on the same day.'
  }
  return errors
}

export function formatHours(hours: number): string {
  const days = hours / 24
  return hours >= 24
    ? `${hours} h (${Number(days.toFixed(2))} ${days === 1 ? 'day' : 'days'})`
    : `${hours} h`
}

export function formatWeekdays(days: number[]): string {
  const sorted = [...days].sort((a, b) => a - b)
  if (sorted.length === 7) return 'Every day'
  const isRun = sorted.length > 2 && sorted.every((d, i) => i === 0 || d === sorted[i - 1] + 1)
  return isRun
    ? `${WEEKDAYS[sorted[0]]}–${WEEKDAYS[sorted.at(-1)!]}`
    : sorted.map((d) => WEEKDAYS[d]).join(', ')
}

export function formatValue(field: PolicyField, v: PolicyVersion): string {
  if (isHourField(field)) return formatHours(v[field] / 60)
  if (field === 'operating_weekdays') return formatWeekdays(v.operating_weekdays)
  if (field === 'opening_time' || field === 'closing_time') return `${v[field].slice(0, 5)} KST`
  return String(v[field])
}

/** The same field formatted from the form, for comparing unsaved values with a saved version. */
export function formatFormValue(field: PolicyField, f: PolicyForm): string {
  if (isHourField(field)) return formatHours(Number(f[field]))
  if (field === 'operating_weekdays') return formatWeekdays(f.operating_weekdays)
  if (field === 'opening_time' || field === 'closing_time') return `${f[field]} KST`
  return f[field]
}

export function changedFields(before: PolicyVersion, after: PolicyVersion): PolicyField[] {
  return POLICY_FIELDS.filter((f) => formatValue(f, before) !== formatValue(f, after))
}

export const policyKey = (providerId: number, ...rest: string[]) =>
  ['provider', providerId, 'lending-policy', ...rest] as const

const policyPath = (providerId: number) => `/providers/${providerId}/lending-policy`

export function useLendingPolicy(providerId: number) {
  return useQuery({
    queryKey: policyKey(providerId),
    queryFn: ({ signal }) => api.get<PolicyVersion>(policyPath(providerId), { signal }),
  })
}

export function usePolicyHistory(providerId: number) {
  return useQuery({
    queryKey: policyKey(providerId, 'history'),
    queryFn: ({ signal }) =>
      api.get<PolicyVersion[]>(`${policyPath(providerId)}/history`, { signal }),
  })
}

export function useSavePolicy(providerId: number) {
  const qc = useQueryClient()
  const refresh = (current: PolicyVersion) => {
    qc.setQueryData(policyKey(providerId), current)
    return qc.invalidateQueries({ queryKey: policyKey(providerId, 'history') })
  }
  return useMutation({
    mutationFn: (body: PolicyUpdate) => api.put<PolicyVersion>(policyPath(providerId), body),
    onSuccess: refresh,
    onError: (error) => {
      const conflict = conflictOf(error)
      if (conflict) return refresh(conflict.current)
      if (error instanceof ApiError && error.status === 403) {
        return qc.invalidateQueries({ queryKey: ['orgs', 'mine'] })
      }
    },
  })
}

export function conflictOf(error: unknown): PolicyConflict | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const detail = error.detail as Partial<PolicyConflict> | null
  return detail?.code === 'policy_version_conflict' ? (detail as PolicyConflict) : null
}

/** A failed save as per-field messages plus one general message with the next step. */
export function saveErrors(error: unknown): { fields: PolicyErrors; general?: string } {
  if (!(error instanceof ApiError)) {
    return {
      fields: {},
      general:
        "Couldn't reach the server, so nothing was saved. Your edits are still here: check your connection and press Save again.",
    }
  }
  const keep = 'Your edits are still in the form.'
  switch (error.status) {
    case 401:
      return {
        fields: {},
        general: `Your session has ended, so nothing was saved. ${keep} Log in again in a new tab, then come back and press Save.`,
      }
    case 403:
      return {
        fields: {},
        general: `Only a Provider Admin can change the lending policy, and your account no longer has that role here. Nothing was saved. Ask a Provider Admin to make the change.`,
      }
    case 404:
      return {
        fields: {},
        general: `This provider isn't available to your account any more (removed from its staff, or the provider was closed). Nothing was saved.`,
      }
    case 422: {
      const fields: PolicyErrors = {}
      const other: string[] = []
      for (const issue of (Array.isArray(error.detail) ? error.detail : []) as {
        loc?: unknown[]
        msg?: string
      }[]) {
        const field = issue.loc?.at(-1)
        if (POLICY_FIELDS.includes(field as PolicyField)) fields[field as PolicyField] ??= issue.msg
        else other.push(issue.msg ?? 'Invalid value.')
      }
      return {
        fields,
        general:
          `Nothing was saved: some values don't meet the policy rules. ${other.join(' ')}`.trim(),
      }
    }
    default:
      return {
        fields: {},
        general: `The server couldn't save the policy (error ${error.status}). ${keep} Try again in a moment.`,
      }
  }
}
