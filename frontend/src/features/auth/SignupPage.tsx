import { useState, type FormEvent, type InputHTMLAttributes } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router'
import { api, ApiError } from '../../api/client'
import type { components } from '../../api/schema'
import type { Me } from './useMe'

type Ticket = components['schemas']['SignupTicketOut']
type Step = 'email' | 'code' | 'details'
/** Messages keyed by the field the backend named; `form` holds everything else. */
type Errors = Record<string, string>

/** The backend sends {field, message} for input errors and a plain string for 409/429. */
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

/**
 * Sign up in three steps (AUTH-USER-07..10): email -> emailed code -> account details.
 * Owner: Dat. All rules are checked by the backend; this page only shows its answers.
 */
export default function SignupPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()

  const [step, setStep] = useState<Step>('email')
  const [email, setEmail] = useState('')
  const [code, setCode] = useState('')
  const [ticket, setTicket] = useState('')
  const [name, setName] = useState('')
  const [studentId, setStudentId] = useState('')
  const [password, setPassword] = useState('')
  const [acceptTerms, setAcceptTerms] = useState(false) // must start unticked (client QA #5)

  const [errors, setErrors] = useState<Errors>({})
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)

  /** Runs one request; shows its errors and blocks double submits while it is in flight. */
  async function run(action: () => Promise<void>) {
    setBusy(true)
    setErrors({})
    setNotice('')
    try {
      await action()
    } catch (e) {
      setErrors(toErrors(e))
    } finally {
      setBusy(false)
    }
  }

  function sendCode(e: FormEvent) {
    e.preventDefault()
    void run(async () => {
      await api.post('/auth/signup/code', { email })
      setCode('')
      setStep('code')
    })
  }

  function resendCode() {
    void run(async () => {
      await api.post('/auth/signup/code', { email })
      setNotice('We sent a new code. Earlier codes no longer work.')
    })
  }

  function verifyCode(e: FormEvent) {
    e.preventDefault()
    void run(async () => {
      const res = await api.post<Ticket>('/auth/signup/verify', { email, code: code.trim() })
      setTicket(res.signup_ticket)
      setStep('details')
    })
  }

  function createAccount(e: FormEvent) {
    e.preventDefault()
    void run(async () => {
      const me = await api.post<Me>('/auth/signup/complete', {
        signup_ticket: ticket,
        name,
        student_id: studentId,
        password, // sent exactly as typed: no trimming (SEC-POLICY-02)
        accept_terms: acceptTerms,
      })
      qc.setQueryData(['me'], me) // the backend already logged us in (AUTH-USER-10)
      navigate('/')
    })
  }

  function startOver() {
    setStep('email')
    setCode('')
    setTicket('')
    setPassword('')
    setErrors({})
    setNotice('')
  }

  // An expired ticket is not tied to an input, so it is shown with the form-level errors.
  const formError = errors.form ?? errors.signup_ticket

  return (
    <div className="page narrow">
      <h1>Sign up</h1>
      <p className="muted">Step {step === 'email' ? 1 : step === 'code' ? 2 : 3} of 3</p>

      {formError && (
        <p className="error" role="alert">
          {formError}
        </p>
      )}
      {notice && <p role="status">{notice}</p>}

      {step === 'email' && (
        <form className="form card" onSubmit={sendCode} noValidate>
          <Field
            label="KAIST email"
            id="email"
            type="email"
            autoComplete="email"
            placeholder="you@kaist.ac.kr"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            error={errors.email}
            autoFocus
          />
          <button type="submit" disabled={busy}>
            Send code
          </button>
        </form>
      )}

      {step === 'code' && (
        <form className="form card" onSubmit={verifyCode} noValidate>
          <p>
            If <strong>{email}</strong> can be registered, we sent it a 6-digit code. It is valid
            for 10 minutes.
          </p>
          <Field
            label="Code"
            id="code"
            inputMode="numeric"
            autoComplete="one-time-code"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            error={errors.code}
            autoFocus
          />
          <button type="submit" disabled={busy}>
            Verify
          </button>
          <p className="muted">
            No email?{' '}
            <button type="button" className="link" onClick={resendCode} disabled={busy}>
              Send a new code
            </button>{' '}
            or{' '}
            <button type="button" className="link" onClick={startOver} disabled={busy}>
              use a different email
            </button>
            .
          </p>
        </form>
      )}

      {step === 'details' && (
        <form className="form card" onSubmit={createAccount} noValidate>
          <Field
            label="Name"
            id="name"
            autoComplete="name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            error={errors.name}
            autoFocus
          />
          <Field
            label="Student ID"
            id="student_id"
            value={studentId}
            onChange={(e) => setStudentId(e.target.value)}
            error={errors.student_id}
          />
          <Field
            label="Password"
            id="password"
            type="password"
            autoComplete="new-password"
            hint="12 to 128 characters. A few uncommon words work well."
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            error={errors.password}
          />
          <div className="field">
            <label className="check">
              <input
                type="checkbox"
                checked={acceptTerms}
                onChange={(e) => setAcceptTerms(e.target.checked)}
                aria-invalid={errors.accept_terms ? true : undefined}
                aria-describedby={errors.accept_terms ? 'accept_terms-error' : undefined}
              />
              <span>
                I agree to the{' '}
                <a href="/terms" target="_blank" rel="noreferrer">
                  Terms of Service
                </a>{' '}
                and{' '}
                <a href="/privacy" target="_blank" rel="noreferrer">
                  Privacy Policy
                </a>
                .
              </span>
            </label>
            {errors.accept_terms && (
              <p className="error" id="accept_terms-error">
                {errors.accept_terms}
              </p>
            )}
          </div>
          <button type="submit" disabled={busy}>
            Create account
          </button>
          {errors.signup_ticket && (
            <button type="button" className="link" onClick={startOver}>
              Start again
            </button>
          )}
        </form>
      )}

      <p className="muted">
        Already have an account? <Link to="/login">Log in</Link>
      </p>
    </div>
  )
}

type FieldProps = InputHTMLAttributes<HTMLInputElement> & {
  id: string
  label: string
  hint?: string
  error?: string
}

/** A labelled input with its error message right under it. */
function Field({ id, label, hint, error, ...input }: FieldProps) {
  const describedBy = error ? `${id}-error` : hint ? `${id}-hint` : undefined
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        {...input}
      />
      {hint && !error && (
        <p className="muted" id={`${id}-hint`}>
          {hint}
        </p>
      )}
      {error && (
        <p className="error" id={`${id}-error`}>
          {error}
        </p>
      )}
    </div>
  )
}
