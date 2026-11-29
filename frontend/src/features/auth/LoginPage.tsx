import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router'
import { api } from '../../api/client'
import type { Me } from './useMe'

/**
 * Owner: Dat. Replace the top half with the real login form (email + password -> TOTP if
 * required -> new-device email code). Keep the dev picker below it, visible only in dev.
 */
export default function LoginPage() {
  return (
    <div className="page narrow">
      <h1>Log in</h1>
      <p className="muted">Real login form goes here (Dat, docs/tasks/dat.md).</p>
      <p>
        New to Rentory? <Link to="/signup">Sign up</Link>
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
