import { ApiError } from '../../api/client'

export function operatorTasksPath(providerId: number) {
  return `/operator?provider=${providerId}`
}

/** Bits shared by the borrower and operator loan pages. Owner: Minh. */

export const thumb = { width: 120, height: 90, objectFit: 'cover', borderRadius: 6 } as const
export const check = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 6,
  marginRight: 12,
} as const

export const STATE: Record<string, string> = {
  on_loan: 'Not returned',
  awaiting_online_confirmation: 'Return requested, waiting for collection',
  awaiting_inspection: 'Collected, waiting for inspection',
  inspected_normal: 'Returned',
  inspected_damaged: 'Returned (damaged)',
  loss_closed: 'Closed as lost',
}

export function messageOf(e: unknown) {
  if (e instanceof ApiError && typeof e.detail === 'string') return e.detail
  return 'Something went wrong. Please try again.'
}

export function toggle(ids: number[], id: number) {
  return ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]
}
