import { createContext, useContext } from 'react'
import type { MyOrg, Role } from './useMyOrgs'

/**
 * Org scoping, Slack/Discord style (client QA #6). Owner: Son.
 *
 *   const { activeOrg, canBorrow } = useActiveOrg()
 *   useQuery({ queryKey: orgKey(activeOrg.org.id, 'reservations'), ... })
 *
 *   const { provider, select } = useSelectedProvider()
 *   select({ id: 3, name: 'KAIST Clubs Union' })   // from the provider directory
 *
 * Rules for everyone reading these hooks:
 * - Put the org id FIRST in every org-scoped query key via orgKey(). On switch, all of the old
 *   org's queries are dropped, so data never leaks across orgs.
 * - Pages under AppLayout remount when the active org changes, so a half-filled form is thrown
 *   away, never submitted in the new scope (4.1.2, PROVIDER-DIR-03). Still send the org id
 *   explicitly in the request path, as the server checks the role there (AUTH-PERM-08).
 */

export type OrgScope = {
  /** Active borrower org (personal or group) with the user's role. Null only while loading. */
  activeOrg: MyOrg | null
  /** Borrower orgs the user may switch to (personal first). */
  borrowerOrgs: MyOrg[]
  /** Provider orgs where the user is staff (for the operator screens). */
  providerMemberships: MyOrg[]
  /** Owner/Admin/Editor of the active org. Hide edit buttons otherwise; the server still checks. */
  canBorrow: boolean
  isPending: boolean
  /** Asks the current page first if it has unsaved edits (see leaveGuard.ts). */
  switchOrg: (orgId: number) => Promise<void>
  provider: SelectedProvider | null
  selectProvider: (p: SelectedProvider | null) => void
}

export type SelectedProvider = { id: number; name: string }

export const OrgScopeContext = createContext<OrgScope | null>(null)

function useOrgScope(): OrgScope {
  const scope = useContext(OrgScopeContext)
  if (!scope) throw new Error('useActiveOrg/useSelectedProvider must be used inside AppLayout')
  return scope
}

/** The active borrower organization ("Acting as") and how to switch it. */
export function useActiveOrg() {
  const s = useOrgScope()
  return {
    activeOrg: s.activeOrg,
    role: s.activeOrg?.role as Role | undefined,
    borrowerOrgs: s.borrowerOrgs,
    providerMemberships: s.providerMemberships,
    canBorrow: s.canBorrow,
    isPending: s.isPending,
    switchOrg: s.switchOrg,
  }
}

/** The provider being browsed. Separate from the active org (UI-GENERAL-04). */
export function useSelectedProvider() {
  const s = useOrgScope()
  return {
    provider: s.provider,
    select: s.selectProvider,
    clear: () => s.selectProvider(null),
  }
}

/** Query key for data that belongs to one borrower org, e.g. orgKey(id, 'reservations', page). */
export function orgKey(orgId: number, ...rest: unknown[]) {
  return ['org', orgId, ...rest] as const
}
