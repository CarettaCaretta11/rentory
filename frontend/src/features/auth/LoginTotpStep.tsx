import { useMutation } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { api, ApiError } from '../../api/client'
import type { Me } from './useMe'

/**
 * Two-factor step of a login (D3: AUTH-TOTP-06/07, SEC-POLICY-08/09). Owner: Dat. The
 * password was right and the account has two-factor authentication on, so the session only
 * starts once a code from the authenticator app, or a recovery code, is entered here. A
 * remembered browser still gets this step; it only skips the emailed code.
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

export default function LoginTotpStep({
  onDone,
  onEmailCode,
  onRestart,
}: {
  /** 200: logged in. */
  onDone: (me: Me) => void
  /** 202: this browser isn't remembered, so a code was emailed next (D7). */
  onEmailCode: () => void
  onRestart: () => void
}) {
  const [code, setCode] = useState('')
  const [recovery, setRecovery] = useState(false)
  const verify = useMutation({
    mutationFn: () =>
      api.post<Me | { step: string }>('/auth/login/totp', { code: code.replace(/[\s-]/g, '') }),
    onSuccess: (result) => {
      if ('step' in result) onEmailCode()
      else onDone(result)
    },
    onError: () => setCode(''),
  })
  // 401 = this pending login is over (it timed out, or 5 wrong codes).
  const over = verify.error instanceof ApiError && verify.error.status === 401

  function submit(e: FormEvent) {
    e.preventDefault()
    if (!verify.isPending && code.trim()) verify.mutate()
  }

  function toggle() {
    setRecovery(!recovery)
    setCode('')
    verify.reset()
  }

  return (
    <form className="form card" onSubmit={submit} noValidate>
      <h2>Two-factor authentication</h2>
      <p>
        {recovery
          ? 'Enter one of the 8-digit recovery codes you saved. Each one works once.'
          : 'Enter the 6-digit code from your authenticator app.'}
      </p>
      {verify.isError && (
        <p className="error" role="alert">
          {message(verify.error)}
        </p>
      )}
      {!over && (
        <>
          <div className="field">
            <label htmlFor="login-totp">{recovery ? 'Recovery code' : 'Code from the app'}</label>
            <input
              key={recovery ? 'recovery' : 'app'}
              id="login-totp"
              inputMode="numeric"
              autoComplete={recovery ? 'off' : 'one-time-code'}
              maxLength={recovery ? 12 : 8}
              value={code}
              onChange={(e) => setCode(e.target.value)}
              autoFocus
            />
          </div>
          <button type="submit" disabled={verify.isPending || !code.trim()}>
            Continue
          </button>
        </>
      )}
      <div className="actions">
        {!over && (
          <button type="button" className="link" onClick={toggle}>
            {recovery ? 'Use the app code instead' : 'Use a recovery code'}
          </button>
        )}
        <button type="button" className="link" onClick={onRestart}>
          {over ? 'Start again' : 'Use a different account'}
        </button>
      </div>
    </form>
  )
}
