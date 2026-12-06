import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import type { components } from '../../api/schema'
import { withReauth } from '../auth/reauth'
import { refreshMembers } from './members'

/** Data hooks for ownership transfer (S7: ORG-MEMBER-05). */

export type Transfer = components['schemas']['OwnershipTransferOut']
export type OfferForMe = components['schemas']['OwnershipOfferForMe']
type MyOrg = components['schemas']['MyOrgOut']

const MINE = ['orgs', 'ownership-offers', 'mine'] as const
const transferKey = (orgId: number) => ['org', orgId, 'ownership-transfer'] as const
const transferPath = (orgId: number) => `/orgs/${orgId}/ownership-transfer`

/** Roles may have changed (e.g. the offer was accepted meanwhile), so refresh them too. */
function refreshAll(qc: ReturnType<typeof useQueryClient>, orgId: number) {
  qc.invalidateQueries({ queryKey: transferKey(orgId) })
  qc.invalidateQueries({ queryKey: ['orgs', 'mine'] })
  refreshMembers(qc, orgId)
}

export function usePendingTransfer(orgId: number) {
  return useQuery({
    queryKey: transferKey(orgId),
    queryFn: ({ signal }) => api.get<Transfer | null>(transferPath(orgId), { signal }),
  })
}

export function useOfferOwnership(orgId: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (userId: number) =>
      withReauth('org.owner.transfer', `${orgId}:${userId}`, () =>
        api.post<Transfer>(transferPath(orgId), { user_id: userId }),
      ),
    onSettled: () => refreshAll(qc, orgId),
  })
}

export function useCancelOffer(orgId: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => api.post<void>(`${transferPath(orgId)}/cancel`),
    onSettled: () => refreshAll(qc, orgId),
  })
}

export function useMyOffers() {
  return useQuery({
    queryKey: MINE,
    queryFn: ({ signal }) => api.get<OfferForMe[]>('/orgs/ownership-transfers/mine', { signal }),
  })
}

export function useAnswerOffer() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ offer, accept }: { offer: OfferForMe; accept: boolean }) =>
      accept
        ? withReauth('org.owner.accept', String(offer.id), () =>
            api.post<MyOrg>(`/orgs/ownership-transfers/${offer.id}/accept`),
          )
        : api.post<void>(`/orgs/ownership-transfers/${offer.id}/decline`).then(() => null),
    onSuccess: (_, { offer }) =>
      qc.setQueryData<OfferForMe[]>(MINE, (list) => list?.filter((o) => o.id !== offer.id)),
    onSettled: (_, __, { offer }) => {
      qc.invalidateQueries({ queryKey: MINE })
      refreshAll(qc, offer.org.id)
    },
  })
}
