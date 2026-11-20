import { NavLink, Navigate, Outlet, useNavigate } from 'react-router'
import { useLogout, useMe } from '../features/auth/useMe'

/**
 * Shell for every logged-in page. Owner: Kamran.
 * Son replaces the two placeholders with the real provider selector and active
 * borrower-organization selector - they must stay two separate controls (UI-GENERAL-04).
 */
export default function AppLayout() {
  const me = useMe()
  const logout = useLogout()
  const navigate = useNavigate()

  if (me.isPending) return <p className="page">Loading…</p>
  if (!me.data) return <Navigate to="/login" replace />

  return (
    <div className="app">
      <header className="topbar">
        <strong className="brand">Rentory</strong>
        <nav>
          <NavLink to="/providers">Providers</NavLink>
          <NavLink to="/reservations">My reservations</NavLink>
          <NavLink to="/orgs">Organizations</NavLink>
          <NavLink to="/operator">Operator</NavLink>
          {me.data.is_platform_admin && <NavLink to="/admin">Platform admin</NavLink>}
          <NavLink to="/notifications">Notifications</NavLink>
        </nav>
        <div className="context">
          <span className="pill">Provider: —</span>
          <span className="pill">Acting as: personal</span>
        </div>
        <div className="user">
          {me.data.name}
          <button
            className="link"
            onClick={() => logout.mutate(undefined, { onSettled: () => navigate('/login') })}
          >
            Log out
          </button>
        </div>
      </header>
      <main className="page">
        <Outlet />
      </main>
    </div>
  )
}
