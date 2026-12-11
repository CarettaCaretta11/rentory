import { ApiError } from '../../api/client'

/**
 * Re-authentication for sensitive actions (D4, SEC-POLICY-14). Owner: Dat.
 *
 * Wrap the request that does the sensitive action:
 *
 *   await withReauth('org.application.approve', app.id, () =>
 *     api.post(`/orgs/applications/${app.id}/approve`),
 *   )
 *
 * If the backend answers 403 "reauth_required", the user is asked for their password, and for
 * a two-factor code if they turned that on (<ReauthHost />, mounted once in main.tsx). A
 * grant is created with POST /auth/reauth, and the request is sent again, once. `action` and
 * `target` must be the same values the backend passes to consume_reauth().
 */

export type ReauthRequest = {
  action: string
  target: string
  resolve: () => void
  reject: (reason: unknown) => void
}

/** Thrown by withReauth when the user closes the password dialog. Nothing was changed. */
export class ReauthCancelled extends Error {
  constructor() {
    super('Re-authentication was cancelled.')
    this.name = 'ReauthCancelled'
  }
}

/** Set by <ReauthHost /> while it is mounted; it opens the password dialog. */
export const reauthBridge: { open: ((request: ReauthRequest) => void) | null } = { open: null }

export function isReauthRequired(e: unknown): boolean {
  return e instanceof ApiError && e.status === 403 && e.detail === 'reauth_required'
}

export async function withReauth<T>(
  action: string,
  target: string | number,
  fn: () => Promise<T>,
): Promise<T> {
  try {
    return await fn()
  } catch (e) {
    if (!isReauthRequired(e)) throw e
  }
  await new Promise<void>((resolve, reject) => {
    if (!reauthBridge.open) {
      reject(new Error('<ReauthHost /> is not mounted.'))
      return
    }
    reauthBridge.open({ action, target: String(target), resolve, reject })
  })
  return fn() // retried once: a second "reauth_required" is thrown to the caller
}
