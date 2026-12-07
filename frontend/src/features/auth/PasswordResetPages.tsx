import { useState, type FormEvent } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router'
import { api, ApiError } from '../../api/client'

/**
 * Password reset (D8, AUTH-USER-13). Owner: Dat. Both pages are public.
 *   /forgot-password        ask for a link by email
 *   /reset-password?token=  choose the new password with the emailed link
 */

type Errors = Record<string, string>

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

export function ForgotPasswordPage() {
  const [email, setEmail] = useState('')
  const request = useMutation({
    mutationFn: () => api.post('/auth/password-reset', { email }),
  })
  const errors = request.error ? toErrors(request.error) : {}

  function submit(e: FormEvent) {
    e.preventDefault()
    if (!request.isPending) request.mutate()
  }

  return (
    <div className="page narrow">
      <h1>Forgot your password?</h1>
      {request.isSuccess ? (
        // The same message whether or not the address has an account (AUTH-USER-13).
        <p role="status">
          If <strong>{email}</strong> has a Rentory account, we sent it a link to choose a new
          password. The link works once and is valid for 10 minutes.
        </p>
      ) : (
        <form className="form card" onSubmit={submit} noValidate>
          <div className="field">
            <label htmlFor="reset-email">KAIST email</label>
            <input
              id="reset-email"
              type="email"
              autoComplete="username"
              placeholder="you@kaist.ac.kr"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              aria-invalid={errors.email ? true : undefined}
              autoFocus
            />
            {errors.email && <p className="error">{errors.email}</p>}
          </div>
          {errors.form && (
            <p className="error" role="alert">
              {errors.form}
            </p>
          )}
          <button type="submit" disabled={request.isPending}>
            Send reset link
          </button>
        </form>
      )}
      <p className="muted">
        <Link to="/login">Back to log in</Link>
      </p>
    </div>
  )
}

export function ResetPasswordPage() {
  const [params] = useSearchParams()
  const token = params.get('token') ?? ''
  const [password, setPassword] = useState('')
  const reset = useMutation({
    mutationFn: () => api.post('/auth/password-reset/confirm', { token, new_password: password }),
  })
  const errors = reset.error ? toErrors(reset.error) : {}
  // A bad or expired link is not something the user can fix in this form.
  const linkError = errors.token ?? (token ? '' : 'This page needs the link from the email.')

  function submit(e: FormEvent) {
    e.preventDefault()
    if (!reset.isPending) reset.mutate()
  }

  return (
    <div className="page narrow">
      <h1>Choose a new password</h1>
      {reset.isSuccess ? (
        <p role="status">
          Your password was changed and every device was logged out.{' '}
          <Link to="/login">Log in with your new password</Link>.
        </p>
      ) : linkError ? (
        <p className="error" role="alert">
          {linkError} <Link to="/forgot-password">Request a new link</Link>.
        </p>
      ) : (
        <form className="form card" onSubmit={submit} noValidate>
          <div className="field">
            <label htmlFor="reset-new-password">New password</label>
            <input
              id="reset-new-password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              aria-invalid={errors.new_password ? true : undefined}
              autoFocus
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
          <button type="submit" disabled={reset.isPending}>
            Change password
          </button>
        </form>
      )}
      <p className="muted">
        <Link to="/login">Back to log in</Link>
      </p>
    </div>
  )
}
