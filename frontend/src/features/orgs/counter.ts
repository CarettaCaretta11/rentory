import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { components } from '../../api/schema'

export type Counter = components['schemas']['Counter']
export type CounterField = keyof Counter
export type CounterErrors = Partial<Record<CounterField, string>>

export const COUNTER_FIELDS: CounterField[] = ['place_name', 'location_guidance']
export const COUNTER_LABEL: Record<CounterField, string> = {
  place_name: 'Place name',
  location_guidance: 'Location guidance',
}
export const COUNTER_MAX_LENGTH: Record<CounterField, number> = {
  place_name: 100,
  location_guidance: 200,
}

export const EMPTY_COUNTER: Counter = { place_name: '', location_guidance: '' }

export function validateCounter(form: Counter): CounterErrors {
  const errors: CounterErrors = {}
  for (const f of COUNTER_FIELDS) {
    const length = [...form[f].trim()].length // characters, as the server counts them
    if (length === 0) errors[f] = `Enter the ${COUNTER_LABEL[f].toLowerCase()}.`
    else if (length > COUNTER_MAX_LENGTH[f])
      errors[f] = `Use at most ${COUNTER_MAX_LENGTH[f]} characters.`
  }
  return errors
}

export const sameCounter = (a: Counter, b: Counter) =>
  COUNTER_FIELDS.every((f) => a[f].trim() === b[f].trim())

const counterKey = (providerId: number) => ['provider', providerId, 'counter'] as const
const counterPath = (providerId: number) => `/providers/${providerId}/counter`

export function useCounter(providerId: number) {
  return useQuery({
    queryKey: counterKey(providerId),
    queryFn: ({ signal }) => api.get<Counter | null>(counterPath(providerId), { signal }),
  })
}

export function useSaveCounter(providerId: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: Counter) => api.put<Counter>(counterPath(providerId), body),
    // A load still in flight would otherwise land after the save with the old value.
    onMutate: () => qc.cancelQueries({ queryKey: counterKey(providerId) }),
    onSuccess: async (saved) => {
      await qc.cancelQueries({ queryKey: counterKey(providerId) })
      qc.setQueryData(counterKey(providerId), saved)
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 403) {
        return qc.invalidateQueries({ queryKey: ['orgs', 'mine'] })
      }
    },
  })
}

export function counterSaveErrors(error: unknown): { fields: CounterErrors; general?: string } {
  if (!(error instanceof ApiError)) {
    return {
      fields: {},
      general:
        "Couldn't reach the server, so the counter wasn't saved. Your edits are still here: check your connection and press Save again.",
    }
  }
  switch (error.status) {
    case 401:
      return {
        fields: {},
        general:
          "Your session has ended, so the counter wasn't saved. Log in again in a new tab, then come back and press Save.",
      }
    case 403:
      return {
        fields: {},
        general:
          'Only a Provider Admin can change the counter, and your account no longer has that role here. Nothing was saved.',
      }
    case 404:
      return {
        fields: {},
        general: "This provider isn't available to your account any more. Nothing was saved.",
      }
    case 422: {
      const fields: CounterErrors = {}
      for (const issue of (Array.isArray(error.detail) ? error.detail : []) as {
        loc?: unknown[]
        msg?: string
      }[]) {
        const field = issue.loc?.at(-1) as CounterField
        if (COUNTER_FIELDS.includes(field)) fields[field] ??= issue.msg
      }
      return { fields, general: "The counter wasn't saved. Fix the highlighted values." }
    }
    default:
      return {
        fields: {},
        general: `The server couldn't save the counter (error ${error.status}). Try again in a moment.`,
      }
  }
}
