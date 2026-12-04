import { useState } from 'react'
import { useNavigate } from 'react-router'
import {
  PAGE_SIZE,
  useMarkAllRead,
  useMarkRead,
  useNotificationPage,
  useUnreadCount,
  type Notification,
} from './useNotifications'

const WHEN = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short' })

/**
 * Notification tab (D5, WEB-ALERT-01/02). Owner: Dat.
 * Newest first, 20 per page. Clicking an entry marks it read and opens its link.
 */
export default function NotificationsPage() {
  const [page, setPage] = useState(1)
  const navigate = useNavigate()
  const list = useNotificationPage(page)
  const unread = useUnreadCount()
  const markRead = useMarkRead()
  const markAll = useMarkAllRead()

  function open(n: Notification) {
    const go = () => {
      if (n.link) navigate(n.link)
    }
    if (n.read_at) go()
    else markRead.mutate(n.id, { onSuccess: go })
  }

  const entries = list.data ?? []
  const unreadCount = unread.data?.count ?? 0
  const failed = markRead.isError || markAll.isError

  return (
    <div>
      <h1>Notifications</h1>
      <div className="actions">
        <button onClick={() => markAll.mutate()} disabled={unreadCount === 0 || markAll.isPending}>
          Mark all as read
        </button>
        <span className="muted">
          {unreadCount === 0 ? 'Nothing unread' : `${unreadCount} unread`}
        </span>
      </div>

      {failed && (
        <p className="error" role="alert">
          That did not work. Please try again.
        </p>
      )}
      {list.isPending && <p className="muted">Loading…</p>}
      {list.isError && (
        <p className="error" role="alert">
          Could not load your notifications.
        </p>
      )}
      {list.isSuccess && entries.length === 0 && (
        <p className="muted">{page === 1 ? 'No notifications yet.' : 'No more notifications.'}</p>
      )}

      <ul className="list">
        {entries.map((n) => (
          <li key={n.id}>
            <button onClick={() => open(n)} disabled={markRead.isPending}>
              {n.read_at ? n.title : <strong>{n.title}</strong>}
              {!n.read_at && <span className="badge">New</span>}
              <br />
              <span className="muted">{WHEN.format(new Date(n.created_at))}</span>
            </button>
          </li>
        ))}
      </ul>

      <div className="actions">
        <button onClick={() => setPage(page - 1)} disabled={page === 1}>
          Previous
        </button>
        <span className="muted">Page {page}</span>
        <button onClick={() => setPage(page + 1)} disabled={entries.length < PAGE_SIZE}>
          Next
        </button>
      </div>
    </div>
  )
}
