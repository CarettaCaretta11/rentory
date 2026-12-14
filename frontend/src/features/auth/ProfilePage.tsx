import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import TrustedBrowsers from './TrustedBrowsers'
import TwoFactorSection from './TwoFactorSection'
import { ReauthCancelled, withReauth } from './reauth'
import { useMe, type Me } from './useMe'
import { DeleteAccountSection } from './withdrawal'

/**
 * Profile, password change and session list (D6: AUTH-USER-01/12, AUTH-SESSION-06). Owner: Dat.
 * Password changes and logging out another device ask for the password again (withReauth).
 */

// Mirrors SessionOut in backend/app/auth/schemas.py. Kept here instead of regenerating
// schema.d.ts so this PR does not conflict with the other open frontend PRs.
type SessionRow = {
  id: number
  created_at: string
  last_active_at: string
  expires_at: string
  current: boolean
}

type Errors = Record<string, string>

const WHEN = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short' })
const when = (iso: string) => WHEN.format(new Date(iso))

/** The backend sends {field, message} for input errors and a plain string otherwise. */
function toErrors(e: unknown): Errors {
  if (e instanceof ApiError) {
    const d = e.detail
    if (typeof d === 'string') return { form: d }
    if (d && typeof d === 'object' && 'field' in d && 'message' in d) {
      return { [String(d.field)]: String(d.message) }
    }
  }
  return { form: 'Something went wrong. Please try again.' }
}

export default function ProfilePage() {
  const me = useMe()
  if (!me.data) return null // AppLayout only renders pages for a logged-in user
  return (
    <div style={{ display: 'grid', gap: 16, maxWidth: 560 }}>
      <h1>Profile</h1>
      <ProfileForm key={me.data.id} me={me.data} />
      <EmailSettings me={me.data} />
      <PasswordForm me={me.data} />
      <TwoFactorSection me={me.data} />
      <TrustedBrowsers />
      <Sessions />
      <DeleteAccountSection me={me.data} />
    </div>
  )
}

function ProfileForm({ me }: { me: Me }) {
  const qc = useQueryClient()
  const [name, setName] = useState(me.name)
  const [studentId, setStudentId] = useState(me.student_id)
  const save = useMutation({
    mutationFn: () => api.patch<Me>('/auth/me', { name, student_id: studentId }),
    onSuccess: (updated) => {
      qc.setQueryData(['me'], updated)
      setName(updated.name) // show the trimmed values the server stored
      setStudentId(updated.student_id)
    },
  })
  const errors = save.error ? toErrors(save.error) : {}

  function submit(e: FormEvent) {
    e.preventDefault()
    if (!save.isPending) save.mutate()
  }

  return (
    <form className="form card" onSubmit={submit} noValidate>
      <h2>Your details</h2>
      <div className="field">
        <label htmlFor="profile-email">Email</label>
        <input id="profile-email" value={me.email} readOnly disabled />
        <p className="muted">Your email address cannot be changed.</p>
      </div>
      <div className="field">
        <label htmlFor="profile-name">Name</label>
        <input
          id="profile-name"
          autoComplete="name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          aria-invalid={errors.name ? true : undefined}
        />
        {errors.name && <p className="error">{errors.name}</p>}
      </div>
      <div className="field">
        <label htmlFor="profile-student-id">Student ID</label>
        <input
          id="profile-student-id"
          value={studentId}
          onChange={(e) => setStudentId(e.target.value)}
          aria-invalid={errors.student_id ? true : undefined}
        />
        {errors.student_id && <p className="error">{errors.student_id}</p>}
      </div>
      {errors.form && (
        <p className="error" role="alert">
          {errors.form}
        </p>
      )}
      {save.isSuccess && <p role="status">Saved.</p>}
      <button type="submit" disabled={save.isPending}>
        Save
      </button>
    </form>
  )
}

/** Emails for ordinary notifications on/off (D10: MAIL-PREF-01, BR-MAIL-01). Owner: Kamran. */
function EmailSettings({ me }: { me: Me }) {
  const qc = useQueryClient()
  const save = useMutation({
    mutationFn: (on: boolean) =>
      api.put<Me>('/auth/me/notification-settings', { email_notifications: on }),
    onSuccess: (updated) => qc.setQueryData(['me'], updated),
  })
  const on = save.isPending ? save.variables : me.email_notifications

  return (
    <section className="card">
      <h2>Email notifications</h2>
      <label>
        <input
          type="checkbox"
          checked={on}
          disabled={save.isPending}
          onChange={(e) => save.mutate(e.target.checked)}
        />{' '}
        Email me about my reservations and loans
      </label>
      <p className="muted">
        {on
          ? 'You get an email for each new notification, as well as the Notifications tab.'
          : "You won't get emails for notifications; they still appear in the Notifications tab."}{' '}
        Security emails (sign-in codes, password changes) are always sent.
      </p>
      {save.isError && (
        <p className="error" role="alert">
          Your setting wasn&apos;t saved. Please try again.
        </p>
      )}
      {save.isSuccess && <p role="status">Saved.</p>}
    </section>
  )
}

function PasswordForm({ me }: { me: Me }) {
  const qc = useQueryClient()
  const [password, setPassword] = useState('')
  const change = useMutation({
    mutationFn: () =>
      withReauth('auth.password.change', me.id, () =>
        api.post('/auth/password', { new_password: password }),
      ),
    onSuccess: () => {
      setPassword('')
      void qc.invalidateQueries({ queryKey: ['sessions'] }) // the other devices are gone now
    },
  })
  const cancelled = change.error instanceof ReauthCancelled
  const errors = change.error && !cancelled ? toErrors(change.error) : {}

  function submit(e: FormEvent) {
    e.preventDefault()
    if (!change.isPending) change.mutate()
  }

  return (
    <form className="form card" onSubmit={submit} noValidate>
      <h2>Change password</h2>
      <div className="field">
        <label htmlFor="profile-new-password">New password</label>
        <input
          id="profile-new-password"
          type="password"
          autoComplete="new-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          aria-invalid={errors.new_password ? true : undefined}
        />
        {errors.new_password ? (
          <p className="error">{errors.new_password}</p>
        ) : (
          <p className="muted">12 to 128 characters. A few uncommon words work well.</p>
        )}
      </div>
      {errors.form && (
        <p className="error" role="alert">
          {errors.form}
        </p>
      )}
      {change.isSuccess && (
        <p role="status">Password changed. Your other devices were logged out.</p>
      )}
      <button type="submit" disabled={change.isPending}>
        Change password
      </button>
    </form>
  )
}

function Sessions() {
  const qc = useQueryClient()
  const sessions = useQuery({
    queryKey: ['sessions'],
    queryFn: () => api.get<SessionRow[]>('/auth/sessions'),
  })
  const revoke = useMutation({
    mutationFn: (id: number) =>
      withReauth('auth.session.revoke', id, () => api.delete(`/auth/sessions/${id}`)),
    onSettled: () => qc.invalidateQueries({ queryKey: ['sessions'] }),
  })
  const failed = revoke.isError && !(revoke.error instanceof ReauthCancelled)

  return (
    <section className="card">
      <h2>Where you are logged in</h2>
      {sessions.isPending && <p className="muted">Loading…</p>}
      {sessions.isError && (
        <p className="error" role="alert">
          Could not load your sessions.
        </p>
      )}
      {failed && (
        <p className="error" role="alert">
          That session could not be logged out. Please try again.
        </p>
      )}
      <ul className="list">
        {sessions.data?.map((s) => (
          <li key={s.id}>
            <div>
              Logged in {when(s.created_at)}
              {s.current && <span className="badge">This device</span>}
              <br />
              <span className="muted">
                Last active {when(s.last_active_at)} · expires {when(s.expires_at)}
              </span>
            </div>
            {!s.current && (
              <div className="actions">
                <button onClick={() => revoke.mutate(s.id)} disabled={revoke.isPending}>
                  Log out that device
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}
