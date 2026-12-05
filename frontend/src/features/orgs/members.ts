import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { components } from '../../api/schema'
import { settingsError } from './providerSettings'

/** Data hooks for invitations and members of a group organization (S3). */

export type Member = components['schemas']['Member']
export type Invitation = components['schemas']['InvitationOut']
export type InvitationForMe = components['schemas']['InvitationForMe']
export type MemberRole = components['schemas']['MemberRoleChange']['role']
type MyOrg = components['schemas']['MyOrgOut']

const MINE = ['orgs', 'invitations', 'mine'] as const
const membersKey = (orgId: number) => ['org', orgId, 'members'] as const
const invitationsKey = (orgId: number) => ['org', orgId, 'invitations'] as const

export const membersPath = (orgId: number) => `/orgs/${orgId}/members`
const invitationsPath = (orgId: number) => `/orgs/${orgId}/invitations`

export function useMyInvitations() {
  return useQuery({
    queryKey: MINE,
    queryFn: ({ signal }) => api.get<InvitationForMe[]>('/orgs/invitations/mine', { signal }),
  })
}

export function useAnswerInvitation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, accept }: { id: number; accept: boolean }) =>
      accept
        ? api.post<MyOrg>(`/orgs/invitations/${id}/accept`)
        : api.post<void>(`/orgs/invitations/${id}/decline`).then(() => null),
    onSuccess: (joined, { id }) => {
      qc.setQueryData<InvitationForMe[]>(MINE, (list) => list?.filter((i) => i.id !== id))
      // So the new org can be switched to before /orgs/mine refetches.
      if (joined) {
        qc.setQueryData<MyOrg[]>(['orgs', 'mine'], (orgs) =>
          orgs && !orgs.some((m) => m.org.id === joined.org.id) ? [...orgs, joined] : orgs,
        )
      }
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: MINE })
      qc.invalidateQueries({ queryKey: ['orgs', 'mine'] })
    },
  })
}

export function useMembers(orgId: number) {
  return useQuery({
    queryKey: membersKey(orgId),
    queryFn: ({ signal }) => api.get<Member[]>(membersPath(orgId), { signal }),
  })
}

export function useInvitations(orgId: number) {
  return useQuery({
    queryKey: invitationsKey(orgId),
    queryFn: ({ signal }) => api.get<Invitation[]>(invitationsPath(orgId), { signal }),
  })
}

export function useInvite(orgId: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: { email: string; role: MemberRole }) =>
      api.post<Invitation>(invitationsPath(orgId), body),
    onSettled: () => qc.invalidateQueries({ queryKey: invitationsKey(orgId) }),
  })
}

export function useCancelInvitation(orgId: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => api.post<void>(`${invitationsPath(orgId)}/${id}/cancel`),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: invitationsKey(orgId) })
      qc.invalidateQueries({ queryKey: membersKey(orgId) }) // it may have been accepted meanwhile
    },
  })
}

export const refreshMembers = (qc: ReturnType<typeof useQueryClient>, orgId: number) =>
  qc.invalidateQueries({ queryKey: membersKey(orgId) })

/** The server's own sentence when it gave one, otherwise a general one. */
export function memberError(error: unknown, what: string, managing = true): string {
  if (error instanceof ApiError && error.detail === 'reauth_required') {
    return `Your password wasn't confirmed, so ${what}. Try again.`
  }
  // From the role check rather than this feature: the person's own role or the org changed.
  if (
    managing &&
    error instanceof ApiError &&
    ['Insufficient role', 'Not found'].includes(String(error.detail))
  ) {
    return `You can no longer manage this organization's members, so ${what}. Reload the page.`
  }
  if (error instanceof ApiError && error.status !== 401 && typeof error.detail === 'string') {
    return error.detail
  }
  return settingsError(error, what)
}
