import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { useBlocker } from 'react-router'

/**
 * "You have unsaved changes" for every way out of a page: router navigation (links, Back and
 * Forward, search-param changes), reload/close, and the actions that leave without a navigation
 * first (switching the active org, logging out). Owner: Son.
 *
 *   const leave = useUnsavedChangesGuard(dirty)
 *   <LeaveDialog open={leave.asking} onStay={leave.stay} onLeave={leave.leave} />
 *
 * Actions outside the page that throw it away call `await confirmLeave()` first.
 */

type LeaveCheck = () => Promise<boolean>

type LeaveGuardRegistry = {
  register: (check: LeaveCheck) => () => void
  confirmLeave: () => Promise<boolean>
}

export const LeaveGuardContext = createContext<LeaveGuardRegistry | null>(null)

/** Created once by OrgScopeProvider, which wraps every logged-in page. */
export function useLeaveGuardRegistry(): LeaveGuardRegistry {
  const check = useRef<LeaveCheck | null>(null)
  return useMemo(
    () => ({
      register: (c) => {
        check.current = c
        return () => {
          if (check.current === c) check.current = null
        }
      },
      confirmLeave: () => check.current?.() ?? Promise.resolve(true),
    }),
    [],
  )
}

/** Resolves true when the page has nothing unsaved or the user chose to discard it. */
export function useConfirmLeave(): () => Promise<boolean> {
  const registry = useContext(LeaveGuardContext)
  return registry?.confirmLeave ?? (() => Promise.resolve(true))
}

export function useUnsavedChangesGuard(dirty: boolean) {
  const registry = useContext(LeaveGuardContext)
  // Set once the user chose to leave, so the navigation that follows isn't asked about again.
  const released = useRef(false)
  const [pendingAnswer, setPendingAnswer] = useState<((leave: boolean) => void) | null>(null)

  const blocker = useBlocker(useCallback(() => dirty && !released.current, [dirty]))

  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = '' // still required by some browsers to show the prompt
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  useEffect(() => {
    if (!dirty || !registry) return
    return registry.register(
      () => new Promise<boolean>((resolve) => setPendingAnswer(() => resolve)),
    )
  }, [dirty, registry])

  const answer = (leave: boolean) => {
    if (leave) released.current = true
    if (blocker.state === 'blocked') {
      if (leave) blocker.proceed()
      else blocker.reset()
    }
    pendingAnswer?.(leave)
    setPendingAnswer(null)
  }

  return {
    asking: blocker.state === 'blocked' || pendingAnswer !== null,
    stay: () => answer(false),
    leave: () => answer(true),
  }
}
