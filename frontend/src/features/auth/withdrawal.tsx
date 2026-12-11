import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'
import { api, ApiError } from '../../api/client'
import { ReauthCancelled, withReauth } from './reauth'
import { useLogout, type Me } from './useMe'

/**
 * Deleting your own account (D9: AUTH-USER-15..19, BR-ACCOUNT-02). Owner: Dat.
 *
 * <DeleteAccountSection /> sits on the Profile page: it explains what happens, lists what
 * blocks the deletion, and asks for the password again before sending the request.
 * <WithdrawalPendingPage /> is all a user sees while their account is being deleted: keep
 * the account (before the deadline) or log out.
 */

// Mirror UserOut / WithdrawalCheck in backend/app/auth/schemas.py. Kept here instead of
// regenerating schema.d.ts so this PR does not conflict with the other open frontend PRs.
export type Account = Me & { account_state?: string; withdrawal_deadline?: string | null }
type WithdrawalCheck = {
  blockers: string[]
  will_cancel: string[]
  will_leave: string[]
  grace_hours: number
}

const WHEN = new Intl.DateTimeFormat('en-US', { dateStyle: 'long', timeStyle: 'short' })

function message(e: unknown): string {
  if (e instanceof ApiError && typeof e.detail === 'string') return e.detail
  return 'Something went wrong. Please try again.'
}

export function DeleteAccountSection({ me }: { me: Me }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [understood, setUnderstood] = useState(false)
  const check = useQuery({
    queryKey: ['withdrawal-check'],
    queryFn: () => api.get<WithdrawalCheck>('/auth/withdrawal'),
    enabled: open,
    staleTime: 0,
  })
  const remove = useMutation({
    mutationFn: () => withReauth('auth.withdrawal', me.id, () => api.post('/auth/withdrawal')),
    onSuccess: () => {
      // The server logged this account out everywhere: forget it and everything cached for it.
      qc.setQueryData(['me'], null)
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== 'me' })
      navigate('/login', { replace: true })
    },
    onError: () => void check.refetch(), // show the blocker the server found
  })
  const failed = remove.isError && !(remove.error instanceof ReauthCancelled)
  const days = check.data ? Math.round(check.data.grace_hours / 24) : 30
  const blocked = (check.data?.blockers.length ?? 0) > 0

  if (!open) {
    return (
      <section className="card">
        <h2>Delete account</h2>
        <p className="muted">
          Deletes your account and your personal organization after a 30-day waiting period.
        </p>
        <button onClick={() => setOpen(true)}>Delete my account…</button>
      </section>
    )
  }

  return (
    <section className="card">
      <h2>Delete account</h2>
      {check.isPending && <p className="muted">Checking your account…</p>}
      {check.isError && (
        <p className="error" role="alert">
          Could not check your account. Please try again.
        </p>
      )}
      {check.data && (
        <>
          <p>If you continue:</p>
          <ul>
            <li>
              You are logged out everywhere, and for {days} days ({check.data.grace_hours} hours)
              you can only log in to cancel the deletion. There is no faster option.
            </li>
            <li>
              After that the account can&apos;t be restored. Your name is removed from records that
              other organizations keep.
            </li>
            <li>
              {check.data.will_cancel.length > 0
                ? `These personal reservations are cancelled: ${check.data.will_cancel.join(', ')}.`
                : 'You have no personal reservations waiting for pickup.'}
            </li>
            <li>
              {check.data.will_leave.length > 0
                ? `You leave ${check.data.will_leave.join(', ')}. Cancelling the deletion does not bring these memberships back.`
                : 'You are not a member of any club or provider.'}
            </li>
          </ul>
          {blocked && (
            <div role="alert">
              <p className="error">Settle these first:</p>
              <ul>
                {check.data.blockers.map((b) => (
                  <li key={b}>{b}</li>
                ))}
              </ul>
            </div>
          )}
          {!blocked && (
            <label>
              <input
                type="checkbox"
                checked={understood}
                onChange={(e) => setUnderstood(e.target.checked)}
              />{' '}
              I understand, delete my account
            </label>
          )}
        </>
      )}
      {failed && (
        <p className="error" role="alert">
          {message(remove.error)}
        </p>
      )}
      <div className="actions">
        <button
          onClick={() => remove.mutate()}
          disabled={!check.data || blocked || !understood || remove.isPending}
        >
          Delete my account
        </button>
        <button
          className="link"
          onClick={() => {
            setOpen(false)
            setUnderstood(false)
            remove.reset()
          }}
        >
          Keep it
        </button>
      </div>
    </section>
  )
}

export function WithdrawalPendingPage({ me }: { me: Account }) {
  const qc = useQueryClient()
  const logout = useLogout()
  const keep = useMutation({
    mutationFn: () => api.post<Me>('/auth/withdrawal/cancel'),
    onSuccess: (restored) => qc.setQueryData(['me'], restored), // AppLayout shows the app again
  })
  const deadline = me.withdrawal_deadline ? WHEN.format(new Date(me.withdrawal_deadline)) : null

  return (
    <div className="page narrow">
      <p className="brand auth-brand">Rentory</p>
      <section className="card">
        <h1>Your account is being deleted</h1>
        <p>
          {me.email} is scheduled for deletion
          {deadline ? ` on ${deadline}` : ''}. Until then you can keep it; after that it can&apos;t
          be restored.
        </p>
        <p className="muted">
          Keeping the account brings back the account and your personal organization only. Club and
          provider memberships and cancelled reservations are not restored.
        </p>
        {keep.isError && (
          <p className="error" role="alert">
            {message(keep.error)}
          </p>
        )}
        <div className="actions">
          <button onClick={() => keep.mutate()} disabled={keep.isPending}>
            Keep my account
          </button>
          <button className="link" onClick={() => logout.mutate()} disabled={logout.isPending}>
            Log out
          </button>
        </div>
      </section>
    </div>
  )
}
