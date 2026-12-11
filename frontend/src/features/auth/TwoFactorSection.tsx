import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import { ReauthCancelled, withReauth } from './reauth'
import type { Me } from './useMe'

/**
 * Two-factor authentication in the profile (D3, setup part: AUTH-TOTP-01/02/04/05/10).
 * Owner: Dat. Turning it on, turning it off and replacing the recovery codes all ask for the
 * password again (withReauth). Once it is on, every login asks for a code
 * (<LoginTotpStep />).
 */

// These mirror TotpStatusOut, TotpSetupOut and RecoveryCodesOut in backend/app/auth/schemas.py.
// Kept here instead of regenerating schema.d.ts, to avoid conflicts with other open PRs.
type Status = { enabled: boolean; activated_at: string | null; recovery_codes_remaining: number }
type Setup = { secret: string; otpauth_uri: string; qr_svg: string; expires_at: string }
type Codes = { recovery_codes: string[] }

const DAY = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium' })
const TIME = new Intl.DateTimeFormat('en-US', { timeStyle: 'short' })

/** A message for the user, or '' when they simply closed the password dialog. */
function messageOf(e: unknown): string {
  if (!e || e instanceof ReauthCancelled) return ''
  if (e instanceof ApiError) {
    const d = e.detail
    if (typeof d === 'string') return d
    if (d && typeof d === 'object' && 'message' in d) return String(d.message)
  }
  return 'Something went wrong. Please try again.'
}

export default function TwoFactorSection({ me }: { me: Me }) {
  const qc = useQueryClient()
  const [setup, setSetup] = useState<Setup | null>(null)
  const [codes, setCodes] = useState<string[] | null>(null)
  const [code, setCode] = useState('')

  const status = useQuery({
    queryKey: ['totp'],
    queryFn: () => api.get<Status>('/auth/totp'),
  })
  const refresh = () => qc.invalidateQueries({ queryKey: ['totp'] })

  const start = useMutation({
    mutationFn: () =>
      withReauth('auth.totp.setup', me.id, () => api.post<Setup>('/auth/totp/setup')),
    onSuccess: (s) => {
      setSetup(s)
      setCode('')
    },
  })
  const activate = useMutation({
    mutationFn: () => api.post<Codes>('/auth/totp/activate', { code: code.replace(/\s/g, '') }),
    onSuccess: (c) => {
      setSetup(null)
      setCodes(c.recovery_codes)
      void refresh()
    },
    onError: () => setCode(''),
  })
  const reissue = useMutation({
    mutationFn: () =>
      withReauth('auth.totp.recovery', me.id, () => api.post<Codes>('/auth/totp/recovery-codes')),
    onSuccess: (c) => {
      setCodes(c.recovery_codes)
      void refresh()
      void qc.invalidateQueries({ queryKey: ['sessions'] }) // other devices were logged out
    },
  })
  const disable = useMutation({
    mutationFn: () => withReauth('auth.totp.disable', me.id, () => api.delete('/auth/totp')),
    onSuccess: () => {
      setCodes(null)
      void refresh()
    },
  })

  function submitCode(e: FormEvent) {
    e.preventDefault()
    if (!activate.isPending) activate.mutate()
  }

  const error = messageOf(start.error) || messageOf(reissue.error) || messageOf(disable.error) || ''
  const busy = start.isPending || reissue.isPending || disable.isPending

  return (
    <section className="card">
      <h2>Two-factor authentication</h2>

      {status.isPending && <p className="muted">Loading…</p>}
      {status.isError && (
        <p className="error" role="alert">
          Could not load your two-factor settings.
        </p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      {codes && <RecoveryCodes codes={codes} onDone={() => setCodes(null)} />}

      {!codes && setup && (
        <form className="form" onSubmit={submitCode} noValidate>
          <p>
            1. Scan this code with an authenticator app (Google Authenticator, Microsoft
            Authenticator, 1Password and similar).
          </p>
          <img
            src={`data:image/svg+xml;utf8,${encodeURIComponent(setup.qr_svg)}`}
            alt="QR code for your authenticator app"
            width={200}
            height={200}
          />
          <p className="muted">
            Can't scan it? Type this key into the app instead: <code>{setup.secret}</code>
          </p>
          <div className="field">
            <label htmlFor="totp-code">2. Enter the 6-digit code the app shows</label>
            <input
              id="totp-code"
              inputMode="numeric"
              autoComplete="one-time-code"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              aria-invalid={activate.isError ? true : undefined}
            />
            {activate.isError && <p className="error">{messageOf(activate.error)}</p>}
            <p className="muted">
              This setup expires at {TIME.format(new Date(setup.expires_at))}.
            </p>
          </div>
          <div className="actions">
            <button type="submit" disabled={activate.isPending}>
              Turn on
            </button>
            <button type="button" className="link" onClick={() => setSetup(null)}>
              Cancel
            </button>
          </div>
        </form>
      )}

      {!codes && !setup && status.data && !status.data.enabled && (
        <>
          <p className="muted">
            Off. When it is on, logging in will also ask for a code from an app on your phone.
          </p>
          <button onClick={() => start.mutate()} disabled={busy}>
            Set up two-factor authentication
          </button>
        </>
      )}

      {!codes && !setup && status.data?.enabled && (
        <>
          <p>
            On
            {status.data.activated_at && ` since ${DAY.format(new Date(status.data.activated_at))}`}
            . {status.data.recovery_codes_remaining} of 10 recovery codes left.
          </p>
          <div className="actions">
            <button onClick={() => reissue.mutate()} disabled={busy}>
              Get new recovery codes
            </button>
            <button onClick={() => disable.mutate()} disabled={busy}>
              Turn off
            </button>
          </div>
        </>
      )}
    </section>
  )
}

/** The plain recovery codes, shown once (AUTH-TOTP-05): copy or download, then dismiss. */
function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [copied, setCopied] = useState(false)
  const text = codes.join('\n') + '\n'
  const download = `data:text/plain;charset=utf-8,${encodeURIComponent(text)}`

  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
    } catch {
      setCopied(false) // clipboard blocked: the codes are still on screen to copy by hand
    }
  }

  return (
    <div>
      <p>
        <strong>Save these recovery codes now.</strong> Each one works once in place of a code from
        your app, for example when you lose your phone. They are not shown again.
      </p>
      <ul className="list" style={{ gridTemplateColumns: 'repeat(2, 1fr)' }}>
        {codes.map((c) => (
          <li key={c}>
            <code>{c}</code>
          </li>
        ))}
      </ul>
      <div className="actions">
        <button onClick={copy}>{copied ? 'Copied' : 'Copy'}</button>
        <a href={download} download="rentory-recovery-codes.txt">
          Download
        </a>
        <button onClick={onDone}>I saved them</button>
      </div>
    </div>
  )
}
