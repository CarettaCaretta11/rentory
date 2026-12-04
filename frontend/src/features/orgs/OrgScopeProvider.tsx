import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router'
import { LeaveGuardContext, useLeaveGuardRegistry } from './leaveGuard'
import { OrgScopeContext, orgKey, type OrgScope, type SelectedProvider } from './orgScope'
import { CAN_BORROW, useMyOrgs } from './useMyOrgs'

/** Where switching the active org lands, like opening a Slack workspace's home. */
export const ORG_HOME = '/reservations'

// Only ids and a display name live here: no tokens or personal data (SEC-POLICY-18).
// Keyed by user so another account on the same browser starts clean.
const orgStorageKey = (userId: number) => `rentory:activeOrg:${userId}`
const providerStorageKey = (userId: number) => `rentory:provider:${userId}`

function load<T>(key: string): T | null {
  try {
    const raw = localStorage.getItem(key)
    return raw ? (JSON.parse(raw) as T) : null
  } catch {
    return null // storage blocked or corrupt: fall back to defaults
  }
}

function save(key: string, value: unknown) {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, JSON.stringify(value))
  } catch {
    // storage blocked: the choice still holds for this tab
  }
}

export function OrgScopeProvider({ userId, children }: { userId: number; children: ReactNode }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const myOrgs = useMyOrgs()
  const leaveGuard = useLeaveGuardRegistry()

  // Read once per tab; other tabs keep their own active org until reload (no silent switching
  // under a form the user is filling in).
  const [storedOrgId, setStoredOrgId] = useState(() => load<number>(orgStorageKey(userId)))
  const [provider, setProvider] = useState(() => load<SelectedProvider>(providerStorageKey(userId)))

  const { borrowerOrgs, providerMemberships } = useMemo(() => {
    const all = myOrgs.data ?? []
    return {
      borrowerOrgs: all.filter((m) => m.org.kind !== 'provider'),
      providerMemberships: all.filter((m) => m.org.kind === 'provider'),
    }
  }, [myOrgs.data])

  // Stored org if the user is still an active member, otherwise the personal org.
  const activeOrg =
    borrowerOrgs.find((m) => m.org.id === storedOrgId) ??
    borrowerOrgs.find((m) => m.org.kind === 'personal') ??
    null
  const activeOrgId = activeOrg?.org.id

  const switchOrg = useCallback(
    async (orgId: number) => {
      if (orgId === activeOrgId) return
      if (!borrowerOrgs.some((m) => m.org.id === orgId)) return
      // Switching remounts every page, so a page with unsaved edits gets to ask first.
      if (!(await leaveGuard.confirmLeave())) return
      if (activeOrgId !== undefined) qc.removeQueries({ queryKey: orgKey(activeOrgId) })
      setStoredOrgId(orgId)
      save(orgStorageKey(userId), orgId)
      navigate(ORG_HOME)
    },
    [activeOrgId, borrowerOrgs, qc, navigate, userId, leaveGuard],
  )

  const selectProvider = useCallback(
    (p: SelectedProvider | null) => {
      setProvider(p)
      save(providerStorageKey(userId), p)
    },
    [userId],
  )

  const value = useMemo<OrgScope>(
    () => ({
      activeOrg,
      borrowerOrgs,
      providerMemberships,
      canBorrow: activeOrg !== null && CAN_BORROW.includes(activeOrg.role),
      isPending: myOrgs.isPending,
      switchOrg,
      provider,
      selectProvider,
    }),
    [
      activeOrg,
      borrowerOrgs,
      providerMemberships,
      myOrgs.isPending,
      switchOrg,
      provider,
      selectProvider,
    ],
  )

  return (
    <LeaveGuardContext.Provider value={leaveGuard}>
      <OrgScopeContext.Provider value={value}>{children}</OrgScopeContext.Provider>
    </LeaveGuardContext.Provider>
  )
}
