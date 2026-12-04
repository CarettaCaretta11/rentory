import { useUnreadCount } from './useNotifications'

/** The unread count next to "Notifications" in the header. Shows nothing when it is zero. */
export default function UnreadBadge() {
  const { data } = useUnreadCount()
  if (!data || data.count === 0) return null
  return (
    <span className="badge" aria-label={`${data.count} unread`}>
      {data.count > 99 ? '99+' : data.count}
    </span>
  )
}
