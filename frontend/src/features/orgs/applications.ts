import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { components } from '../../api/schema'

export type Application = components['schemas']['ApplicationOut']
export type ApplicationForReview = components['schemas']['ApplicationForReviewOut']
export type ApplicationInput = components['schemas']['ApplicationIn']
export type ApplicationStatus = components['schemas']['ApplicationStatus']

const myApplicationsKey = ['orgs', 'applications', 'mine'] as const
const reviewQueueKey = (status: ApplicationStatus) => ['admin', 'applications', status] as const

export function useMyApplications() {
  return useQuery({
    queryKey: myApplicationsKey,
    queryFn: ({ signal }) => api.get<Application[]>('/orgs/applications/mine', { signal }),
  })
}

export function useSubmitApplication() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: ApplicationInput) => api.post<Application>('/orgs/applications', input),
    onSuccess: () => qc.invalidateQueries({ queryKey: myApplicationsKey }),
  })
}

export function useCancelApplication() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => api.post<Application>(`/orgs/applications/${id}/cancel`),
    onSettled: () => qc.invalidateQueries({ queryKey: myApplicationsKey }),
  })
}

export function useReviewQueue(status: ApplicationStatus) {
  return useQuery({
    queryKey: reviewQueueKey(status),
    queryFn: ({ signal }) =>
      api.get<ApplicationForReview[]>(`/admin/applications?status=${status}`, { signal }),
  })
}

export function useReviewDecision() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (decision: { id: number; approve: true } | { id: number; reason: string }) =>
      'approve' in decision
        ? api.post<ApplicationForReview>(`/admin/applications/${decision.id}/approve`)
        : api.post<ApplicationForReview>(`/admin/applications/${decision.id}/reject`, {
            reason: decision.reason,
          }),
    onSettled: () => qc.invalidateQueries({ queryKey: ['admin', 'applications'] }),
  })
}

type ValidationIssue = { loc: (string | number)[]; msg: string }

export function errorsByField(error: unknown): {
  fields: Record<string, string>
  general?: string
} {
  if (!(error instanceof ApiError))
    return { fields: {}, general: error ? String(error) : undefined }
  if (Array.isArray(error.detail)) {
    const fields: Record<string, string> = {}
    for (const issue of error.detail as ValidationIssue[]) {
      fields[String(issue.loc.at(-1))] ??= issue.msg
    }
    return { fields }
  }
  return { fields: {}, general: error.message }
}

export function formatKst(iso: string) {
  return new Date(iso).toLocaleString('en-GB', {
    timeZone: 'Asia/Seoul',
    dateStyle: 'medium',
    timeStyle: 'short',
  })
}
