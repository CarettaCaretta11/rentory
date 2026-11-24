// Changed by client QA (Nov 20) #6: org switching works like Slack/Discord (one active org at a
// time), and #7: English-only UI for v1.0. See docs/decisions.md.
import { NavLink, Navigate, Outlet, useNavigate } from 'react-router'
import { useLogout, useMe } from '../features/auth/useMe'

/**
 * Shell for every logged-in page. Owner: Kamran.
 * Son replaces the two placeholders with the real provider selector and active
 * borrower-organization selector - they must stay two separate controls (UI-GENERAL-04).
 *
 * Client QA (Nov 20): switching the active org works like switching a Slack workspace or a
 * Discord server. Everything below the header shows ONE org at a time; there are no combined
 * cross-org views. On switch: go to that org's home page and drop org-scoped cached queries.
 * UI text is English only for v1.0 (client QA #7), so no i18n layer yet.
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
