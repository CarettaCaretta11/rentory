// Changed by client QA (Nov 20) #6: org switching works like Slack/Discord (one active org at a
// time), and #7: English-only UI for v1.0. See docs/decisions.md.
import { NavLink, Navigate, Outlet, useNavigate } from 'react-router'
import { useLogout, useMe, type Me } from '../features/auth/useMe'
import {
  ActiveOrgSelector,
  OrgScopeProvider,
  ProviderSelector,
  useActiveOrg,
  useConfirmLeave,
} from '../features/orgs'
import UnreadBadge from '../features/notifications/UnreadBadge'

/**
 * Shell for every logged-in page. Owner: Kamran. The two header selectors are Son's
 * (features/orgs) and must stay two separate controls (UI-GENERAL-04).
 *
 * Client QA (Nov 20): switching the active org works like switching a Slack workspace or a
 * Discord server. Everything below the header shows ONE org at a time; there are no combined
 * cross-org views. On switch: go to that org's home page and drop org-scoped cached queries.
 * UI text is English only for v1.0 (client QA #7), so no i18n layer yet.
 */
export default function AppLayout() {
  const me = useMe()

  if (me.isPending) return <p className="page">Loading…</p>
  if (!me.data) return <Navigate to="/login" replace />

  return (
    <OrgScopeProvider key={me.data.id} userId={me.data.id}>
      <Shell me={me.data} />
    </OrgScopeProvider>
  )
}

function Shell({ me }: { me: Me }) {
  const logout = useLogout()
  const navigate = useNavigate()
  const { activeOrg, providerMemberships } = useActiveOrg()
  const confirmLeave = useConfirmLeave()

  return (
    <div className="app">
      <header className="topbar">
        <strong className="brand">Rentory</strong>
        <nav>
          <NavLink to="/providers">Providers</NavLink>
          {providerMemberships.length > 0 && <NavLink to="/catalog/manage">Manage catalog</NavLink>}
          {providerMemberships.length > 0 && (
            <NavLink to="/provider/policy">Lending policy</NavLink>
          )}
          <NavLink to="/reservations">My reservations</NavLink>
          <NavLink to="/bookmarks">Bookmarks</NavLink>
          <NavLink to="/history">History</NavLink>
          <NavLink to="/orgs">Organizations</NavLink>
          <NavLink to="/operator">Operator</NavLink>
          {me.is_platform_admin && <NavLink to="/admin">Platform admin</NavLink>}
          <NavLink to="/notifications">
            Notifications <UnreadBadge />
          </NavLink>
        </nav>
        <div className="context">
          <ProviderSelector />
          <ActiveOrgSelector />
        </div>
        <div className="user">
          <NavLink to="/profile">{me.name}</NavLink>
          <button
            className="link"
            onClick={async () => {
              if (!(await confirmLeave())) return
              logout.mutate(undefined, { onSettled: () => navigate('/login') })
            }}
          >
            Log out
          </button>
        </div>
      </header>
      <main className="page">
        {/* Remount on org switch: no half-filled form carries over into the new org. */}
        <Outlet key={activeOrg?.org.id ?? 'none'} />
      </main>
    </div>
  )
}
