import { useMutation } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { api, ApiError } from '../../api/client'
import type { Me } from './useMe'

/**
 * Second step of a login from a browser that isn't remembered (D7: AUTH-SESSION-08,
 * SEC-POLICY-15). Owner: Dat. The password was right, a 6-digit code was emailed, and the
 * session only starts once that code is entered here.
 */

/** The backend sends {field, message} for a wrong code and a plain string otherwise. */
function message(e: unknown): string {
  if (e instanceof ApiError) {
    const d = e.detail
    if (typeof d === 'string') return d
    if (d && typeof d === 'object' && 'message' in d) return String(d.message)
  }
  return 'Something went wrong. Please try again.'
}

/** 401 = this pending login is over (10 minutes passed, or 5 wrong codes). */
const isOver = (e: unknown) => e instanceof ApiError && e.status === 401

export default function LoginCodeStep({
  email,
  onDone,
  onRestart,
}: {
  email: string
  onDone: (me: Me) => void
  onRestart: () => void
}) {
  const [code, setCode] = useState('')
  const [remember, setRemember] = useState(false)
  const verify = useMutation({
    mutationFn: () => api.post<Me>('/auth/login/verify', { code, remember }),
    onSuccess: onDone,
    onError: () => setCode(''),
  })
  const resend = useMutation({
    mutationFn: () => api.post('/auth/login/resend'),
    onSuccess: () => verify.reset(),
  })
  const over = isOver(verify.error) || isOver(resend.error)

  function submit(e: FormEvent) {
    e.preventDefault()
    if (!verify.isPending && code.trim()) verify.mutate()
  }

  return (
    <form className="form card" onSubmit={submit} noValidate>
      <h2>Check your email</h2>
      <p>
        We sent a 6-digit code to {email}. Enter it to finish logging in. It expires in 10 minutes.
      </p>
      {verify.isError && (
        <p className="error" role="alert">
          {message(verify.error)}
        </p>
      )}
      {resend.isError && !verify.isError && (
        <p className="error" role="alert">
          {message(resend.error)}
        </p>
      )}
      {resend.isSuccess && !verify.isError && <p role="status">A new code is on its way.</p>}
      {!over && (
        <>
          <div className="field">
            <label htmlFor="login-code">Code from the email</label>
            <input
              id="login-code"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              value={code}
              onChange={(e) => setCode(e.target.value)}
              autoFocus
            />
          </div>
          <label className="remember-browser-choice">
            <input
              type="checkbox"
              checked={remember}
              onChange={(e) => setRemember(e.target.checked)}
            />
            <span>Remember this browser for 90 days</span>
          </label>
          <p className="muted">
            A remembered browser skips this code, never your password. Don&apos;t tick it on a
            shared computer.
          </p>
          <button type="submit" disabled={verify.isPending || !code.trim()}>
            Finish logging in
          </button>
        </>
      )}
      <div className="actions">
        {!over && (
          <button
            type="button"
            className="link"
            onClick={() => resend.mutate()}
            disabled={resend.isPending}
          >
            Send a new code
          </button>
        )}
        <button type="button" className="link" onClick={onRestart}>
          {over ? 'Start again' : 'Use a different account'}
        </button>
      </div>
    </form>
  )
}
