import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import type { components } from '../../api/schema'
import { orgKey } from './orgScope'

/** Data hooks for organization bookmarks (S9, BR-BOOKMARK-01). */

export type Bookmark = components['schemas']['BookmarkOut']
export type BookmarkPage = components['schemas']['BookmarkPage']

const path = (orgId: number) => `/orgs/${orgId}/bookmarks`

export function useBookmarks(
  orgId: number | undefined,
  filter: { page?: number; providerId?: number; itemTypeId?: number } = {},
) {
  return useQuery({
    queryKey: orgKey(orgId ?? 0, 'bookmarks', filter),
    queryFn: ({ signal }) => {
      const q = new URLSearchParams({ page: String(filter.page ?? 1) })
      if (filter.providerId) q.set('provider_id', String(filter.providerId))
      if (filter.itemTypeId) q.set('item_type_id', String(filter.itemTypeId))
      return api.get<BookmarkPage>(`${path(orgId!)}?${q}`, { signal })
    },
    enabled: orgId !== undefined,
    placeholderData: (previous) => previous,
  })
}

export function useAddBookmark(orgId: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (itemTypeId: number) =>
      api.post<Bookmark>(path(orgId), { item_type_id: itemTypeId }),
    onSettled: () => qc.invalidateQueries({ queryKey: orgKey(orgId, 'bookmarks') }),
  })
}

export function useRemoveBookmark(orgId: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (bookmarkId: number) => api.delete<void>(`${path(orgId)}/${bookmarkId}`),
    onSettled: () => qc.invalidateQueries({ queryKey: orgKey(orgId, 'bookmarks') }),
  })
}

export function bookmarkError(error: unknown): string {
  if (error instanceof ApiError) {
    if (typeof error.detail === 'string' && error.status === 409) return error.detail
    if (error.status === 403) return 'Viewers can see bookmarks but not change them.'
    if (error.status === 404) return "This item can't be bookmarked any more."
    return `That didn't work (error ${error.status}). Please try again.`
  }
  return "Couldn't reach the server. Check your connection and try again."
}
