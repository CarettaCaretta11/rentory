import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import type { components } from '../../api/schema'
import { usePolling } from '../../api/usePolling'

/** Data hooks for the notification tab and the header badge (D5). Owner: Dat. */

export type Notification = components['schemas']['NotificationOut']
type UnreadCount = components['schemas']['UnreadCountOut']

export const PAGE_SIZE = 20 // the backend's page size (BR-LIST-01)

// Every key starts with 'notifications', so one invalidation refreshes the list and the badge.
const ALL = ['notifications']

/** Unread count, polled every 30 s in the background so it never extends the session. */
export function useUnreadCount() {
  return usePolling<UnreadCount>([...ALL, 'unread-count'], '/notifications/unread-count')
}

export function useNotificationPage(page: number) {
  return useQuery({
    queryKey: [...ALL, 'page', page],
    queryFn: () => api.get<Notification[]>(`/notifications?page=${page}`),
    placeholderData: (previous) => previous, // keep the old page on screen while the next loads
  })
}

export function useMarkRead() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => api.post<Notification>(`/notifications/${id}/read`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ALL }),
  })
}

export function useMarkAllRead() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => api.post<UnreadCount>('/notifications/read-all'),
    onSuccess: () => qc.invalidateQueries({ queryKey: ALL }),
  })
}
