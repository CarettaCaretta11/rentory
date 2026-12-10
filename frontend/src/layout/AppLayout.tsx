// Changed by client QA (Nov 20) #6: org switching works like Slack/Discord (one active org at a
// time), and #7: English-only UI for v1.0. See docs/decisions.md.
import { useEffect, useRef, type MouseEvent } from 'react'
import { Link, NavLink, Navigate, Outlet, useLocation, useNavigate } from 'react-router'
import { useLogout, useMe, type Me } from '../features/auth/useMe'
import { WithdrawalPendingPage, type Account } from '../features/auth/withdrawal'
import {
  ActiveOrgSelector,
  OrgScopeProvider,
  ProviderSelector,
  useActiveOrg,
  useConfirmLeave,
} from '../features/orgs'
import UnreadBadge from '../features/notifications/UnreadBadge'
import NavIcon, { type NavIconName } from './NavIcon'

/**
 * Shell for every logged-in page. Owner: Kamran. The two header selectors are Son's
 * (features/orgs) and must stay two separate controls (UI-GENERAL-04).
 *
 * Client QA (Nov 20): switching the active org works like switching a Slack workspace or a
 * Discord server. Everything below the header shows ONE org at a time; there are no combined
 * cross-org views. On switch: go to that org's home page and drop org-scoped cached queries.
 * UI text is English only for v1.0 (client QA #7), so no i18n layer yet.
 *
 * Layout follows the SRS mockups (Fig 3.1-3.7): a side bar from tablet width up, and on a phone
 * a bottom tab bar with the other destinations under "More".
 */
export default function AppLayout() {
  const me = useMe()

  if (me.isPending) return <p className="page">Loading…</p>
  if (!me.data) return <Navigate to="/login" replace />
  // An account that is being deleted can only keep the account or log out (D9).
  const account: Account = me.data
  if (account.account_state === 'withdrawal_pending') return <WithdrawalPendingPage me={account} />

  return (
    <OrgScopeProvider key={me.data.id} userId={me.data.id}>
      <Shell me={me.data} />
    </OrgScopeProvider>
  )
}

/** Closes the "More" sheet a link or button in it was clicked in. */
const closeSheet = (e: MouseEvent<Element>) => e.currentTarget.closest('dialog')?.close()

type Dest = { to: string; label: string; short?: string; icon: NavIconName; tab?: boolean }

function Shell({ me }: { me: Me }) {
  const logout = useLogout()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const { activeOrg, providerMemberships } = useActiveOrg()
  const confirmLeave = useConfirmLeave()
  const more = useRef<HTMLDialogElement>(null)

  // The sheet only exists on a phone. Close it if the window grows past that, or the hidden
  // modal would leave the rest of the page inert.
  useEffect(() => {
    const wide = window.matchMedia('(min-width: 768px)')
    const close = () => wide.matches && more.current?.close()
    wide.addEventListener('change', close)
    return () => wide.removeEventListener('change', close)
  }, [])

  const borrowing: Dest[] = [
    { to: '/providers', label: 'Providers', icon: 'providers', tab: true },
    {
      to: '/reservations',
      label: 'My reservations',
      short: 'Reservations',
      icon: 'reservations',
      tab: true,
    },
    { to: '/bookmarks', label: 'Bookmarks', icon: 'bookmarks', tab: true },
    { to: '/history', label: 'History', icon: 'history' },
    { to: '/orgs', label: 'Organizations', short: 'Orgs', icon: 'orgs', tab: true },
  ]
  const lending: Dest[] = [{ to: '/operator', label: 'Operator', icon: 'operator' }]
  if (providerMemberships.length > 0) {
    lending.push({ to: '/catalog/manage', label: 'Manage catalog', icon: 'catalog' })
    lending.push({ to: '/provider/policy', label: 'Lending policy', icon: 'policy' })
  }
  if (me.is_platform_admin) lending.push({ to: '/admin', label: 'Platform admin', icon: 'admin' })

  const inMore: Dest[] = [
    ...[...borrowing, ...lending].filter((d) => !d.tab),
    { to: '/profile', label: me.name, icon: 'profile' },
  ]
  const moreActive = inMore.some((d) => pathname.startsWith(d.to))

  async function logOut() {
    if (!(await confirmLeave())) return
    logout.mutate(undefined, { onSettled: () => navigate('/login') })
  }

  const sideLink = (d: Dest, onClick?: (e: MouseEvent<Element>) => void) => (
    <NavLink key={d.to} to={d.to} className="side-link" onClick={onClick}>
      <NavIcon name={d.icon} />
      <span>{d.label}</span>
    </NavLink>
  )

  return (
    <div className="app">
      <aside className="sidebar">
        <Link to="/providers" className="brand">
          Rentory
        </Link>
        <nav aria-label="Main" className="side-nav">
          {borrowing.map((d) => sideLink(d))}
          <hr />
          {lending.map((d) => sideLink(d))}
        </nav>
        <div className="side-foot">
          <NavLink to="/notifications" className="side-link">
            <NavIcon name="bell" />
            <span>Notifications</span>
            <UnreadBadge />
          </NavLink>
          {sideLink({ to: '/profile', label: me.name, icon: 'profile' })}
          <button className="side-link" onClick={logOut}>
            <NavIcon name="logout" />
            <span>Log out</span>
          </button>
        </div>
      </aside>

      <div className="main-column">
        <header className="topbar">
          <Link to="/providers" className="brand">
            Rentory
          </Link>
          <div className="context">
            <ProviderSelector />
            <ActiveOrgSelector />
          </div>
          <NavLink to="/notifications" className="bell">
            <NavIcon name="bell" />
            <span className="sr-only">Notifications</span>
            <UnreadBadge />
          </NavLink>
        </header>
        <main className="page">
          {/* Remount on org switch: no half-filled form carries over into the new org. */}
          <Outlet key={activeOrg?.org.id ?? 'none'} />
        </main>
      </div>

      <nav aria-label="Main" className="tabbar">
        {borrowing
          .filter((d) => d.tab)
          .map((d) => (
            <NavLink key={d.to} to={d.to} className="tab-link">
              <NavIcon name={d.icon} />
              <span>{d.short ?? d.label}</span>
            </NavLink>
          ))}
        <button
          className={`tab-link${moreActive ? ' active' : ''}`}
          aria-haspopup="dialog"
          onClick={() => more.current?.showModal()}
        >
          <NavIcon name="more" />
          <span>More</span>
        </button>
      </nav>

      <dialog
        ref={more}
        className="more-sheet"
        aria-label="More"
        onClick={(e) => {
          // A click on the backdrop (outside the sheet's content) closes it.
          if (e.target === e.currentTarget) e.currentTarget.close()
        }}
      >
        <div className="more-sheet-body">
          {inMore.map((d) => sideLink(d, closeSheet))}
          <button
            className="side-link"
            onClick={(e) => {
              closeSheet(e)
              logOut()
            }}
          >
            <NavIcon name="logout" />
            <span>Log out</span>
          </button>
        </div>
      </dialog>
    </div>
  )
}
