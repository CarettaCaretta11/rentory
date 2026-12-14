import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router'
import { useState, type FormEvent } from 'react'
import { api, ApiError } from '../../api/client'
import LoginCodeStep from './LoginCodeStep'
import LoginTotpStep from './LoginTotpStep'
import type { Me } from './useMe'

/**
 * Owner: Dat. Email + password login (D2). An account with two-factor authentication then
 * enters a code from its app (D3, <LoginTotpStep />), and a browser that isn't remembered
 * enters a code sent by email (D7, <LoginCodeStep />). Both can apply: app code first.
 * Keep the dev picker below the form, visible only in dev.
 */
export default function LoginPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [step, setStep] = useState<'password' | 'totp' | 'email_code'>('password')

  function finish(me: Me) {
    qc.setQueryData(['me'], me)
    navigate('/')
  }

  const login = useMutation({
    // 200 = the user (logged in). 202 = {step}: 'totp' asks for the app code (D3),
    // 'email_code' means a code was emailed (D7).
    mutationFn: () => api.post<Me | { step: string }>('/auth/login', { email, password }),
    onSuccess: (result) => {
      if ('step' in result) {
        setPassword('')
        setStep(result.step === 'totp' ? 'totp' : 'email_code')
      } else finish(result)
    },
    onError: () => setPassword(''),
  })

  function submit(e: FormEvent) {
    e.preventDefault()
    if (!login.isPending) login.mutate()
  }

  // The backend sends one generic message for a wrong email or password (401) and another
  // while the email is restricted (429); both are plain strings.
  const failure = login.error
  const message = !failure
    ? ''
    : failure instanceof ApiError && typeof failure.detail === 'string'
      ? failure.detail
      : 'Something went wrong. Please try again.'

  return (
    <div className="page narrow">
      <p className="brand auth-brand">Rentory</p>
      <h1>Log in</h1>
      {step === 'totp' ? (
        <LoginTotpStep
          onDone={finish}
          onEmailCode={() => setStep('email_code')}
          onRestart={() => setStep('password')}
        />
      ) : step === 'email_code' ? (
        <LoginCodeStep email={email.trim()} onDone={finish} onRestart={() => setStep('password')} />
      ) : (
        <form className="form card" onSubmit={submit} noValidate>
          {message && (
            <p className="error" role="alert">
              {message}
            </p>
          )}
          <div className="field">
            <label htmlFor="email">KAIST email</label>
            <input
              id="email"
              type="email"
              autoComplete="username"
              placeholder="you@kaist.ac.kr"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoFocus
            />
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <input
              id="password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <button type="submit" disabled={login.isPending}>
            Log in
          </button>
        </form>
      )}
      <p>
        New to Rentory? <Link to="/signup">Sign up</Link> ·{' '}
        <Link to="/forgot-password">Forgot your password?</Link>
      </p>
      {import.meta.env.DEV && <DevLoginPicker />}
    </div>
  )
}

function DevLoginPicker() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const users = useQuery({ queryKey: ['dev-users'], queryFn: () => api.get<Me[]>('/dev/users') })
  const loginAs = useMutation({
    mutationFn: (id: number) => api.post<Me>(`/dev/login-as/${id}`),
    onSuccess: (me) => {
      qc.setQueryData(['me'], me)
      navigate('/')
    },
  })

  return (
    <section className="card">
      <h2>Dev login</h2>
      <p className="muted">Seeded accounts only (run `python -m app.seed` first).</p>
      {users.isError && <p className="error">Backend not reachable.</p>}
      <ul className="list">
        {users.data?.map((u) => (
          <li key={u.id}>
            <button onClick={() => loginAs.mutate(u.id)}>
              {u.name} <span className="muted">· {u.email}</span>
              {u.is_platform_admin && <span className="badge">Platform Admin</span>}
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}
