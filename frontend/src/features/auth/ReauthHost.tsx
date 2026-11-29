import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, ApiError } from '../../api/client'
import { ReauthCancelled, reauthBridge, type ReauthRequest } from './reauth'

/**
 * The password dialog behind withReauth() (see reauth.ts). Mounted once, in main.tsx.
 * Owner: Dat.
 */
export default function ReauthHost() {
  const dialog = useRef<HTMLDialogElement>(null)
  const current = useRef<ReauthRequest | null>(null)
  const [isOpen, setIsOpen] = useState(false)
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    reauthBridge.open = (request) => {
      current.current?.reject(new ReauthCancelled()) // only one dialog at a time
      current.current = request
      setPassword('')
      setError('')
      setIsOpen(true)
    }
    return () => {
      reauthBridge.open = null
      current.current?.reject(new ReauthCancelled())
      current.current = null
    }
  }, [])

  useEffect(() => {
    const el = dialog.current
    if (!el) return
    if (isOpen && !el.open) el.showModal()
    if (!isOpen && el.open) el.close()
  }, [isOpen])

  function finish(settle: (request: ReauthRequest) => void) {
    const request = current.current
    current.current = null
    setIsOpen(false)
    setPassword('')
    if (request) settle(request)
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    const request = current.current
    if (!request || busy) return
    setBusy(true)
    setError('')
    try {
      await api.post('/auth/reauth', {
        password,
        action: request.action,
        target: request.target,
      })
      finish((r) => r.resolve())
    } catch (err) {
      setPassword('')
      setError(messageOf(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <dialog
      ref={dialog}
      aria-labelledby="reauth-title"
      onCancel={(e) => {
        e.preventDefault() // Esc: close through our own state
        finish((r) => r.reject(new ReauthCancelled()))
      }}
    >
      <form className="form" onSubmit={submit} noValidate>
        <h2 id="reauth-title">Confirm your password</h2>
        <p className="muted">This action is sensitive, so we need to check it is really you.</p>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? 'reauth-error' : undefined}
            autoFocus
          />
        </label>
        {error && (
          <p className="error" id="reauth-error" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button type="submit" disabled={busy}>
            Confirm
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => finish((r) => r.reject(new ReauthCancelled()))}
          >
            Cancel
          </button>
        </div>
      </form>
    </dialog>
  )
}

/** 400 {field, message} for a wrong password, a plain string for 429 (too many failures). */
function messageOf(e: unknown): string {
  if (e instanceof ApiError) {
    const d = e.detail
    if (typeof d === 'string') return d
    if (d && typeof d === 'object' && 'message' in d) return String(d.message)
  }
  return 'Something went wrong. Please try again.'
}
