import { useState } from 'react'
import type { components } from '../../api/schema'
import { Link } from 'react-router'
import { CatalogPhotoImage } from '../catalog/CatalogPhoto'
import { LendingTargetLabel } from '../catalog/BrowseCatalogFields'
import {
  bookmarkError,
  useAddBookmark,
  useBookmarks,
  useRemoveBookmark,
  type Bookmark,
} from './bookmarks'
import { useActiveOrg } from './orgScope'

type LendingTarget = components['schemas']['LendingTarget']

/**
 * Bookmarks of the active organization (S9: ORG-BOOKMARK-01..05). Every member sees them;
 * Owners, Admins and Editors can remove them. Newest first, 20 per page.
 */
export default function BookmarksPage() {
  const { activeOrg, canBorrow } = useActiveOrg()
  const [page, setPage] = useState(1)
  const [providerId, setProviderId] = useState<number | undefined>()
  const orgId = activeOrg?.org.id
  const list = useBookmarks(orgId, { page, providerId })
  const remove = useRemoveBookmark(orgId ?? 0)
  const [error, setError] = useState<string | null>(null)

  if (!activeOrg) return <p>Loading…</p>

  // The filter offers the providers seen so far; "All providers" brings the rest back.
  const providers = new Map<number, string>()
  for (const b of list.data?.items ?? []) providers.set(b.provider_id, b.provider_name)

  const data = list.data
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1

  return (
    <div className="bookmarks-page">
      <h1>Bookmarks</h1>
      <p className="muted">
        {activeOrg.org.kind === 'personal' ? (
          <>Your personal saved items</>
        ) : (
          <>
            Saved items of <strong>{activeOrg.org.name}</strong>, shared by everyone in it
          </>
        )}
        {data ? ` · ${data.count} of ${data.limit}` : ''}. A bookmark doesn&apos;t reserve anything.
      </p>

      {(providers.size > 1 || providerId) && (
        <label className="bookmarks-filter">
          Provider{' '}
          <select
            value={providerId ?? ''}
            onChange={(e) => {
              setProviderId(e.target.value ? Number(e.target.value) : undefined)
              setPage(1)
            }}
          >
            <option value="">All providers</option>
            {[...providers].map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </label>
      )}

      {list.isPending && <p>Loading…</p>}
      {list.isError && (
        <p className="error" role="alert">
          Couldn&apos;t load the bookmarks.
        </p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {data && data.items.length === 0 && (
        <p className="muted">
          No bookmarks yet. Open an item from <Link to="/providers">Providers</Link> and press
          &ldquo;Bookmark&rdquo;.
        </p>
      )}

      <ul className="bookmarks-list">
        {data?.items.map((b) => (
          <BookmarkRow
            key={b.id}
            b={b}
            canEdit={canBorrow}
            busy={remove.isPending}
            onRemove={() => {
              setError(null)
              remove.mutate(b.id, { onError: (e) => setError(bookmarkError(e)) })
            }}
          />
        ))}
      </ul>

      {pages > 1 && (
        <div className="actions">
          <button onClick={() => setPage(page - 1)} disabled={page === 1}>
            Previous
          </button>
          <span className="muted">
            Page {page} of {pages}
          </span>
          <button onClick={() => setPage(page + 1)} disabled={page >= pages}>
            Next
          </button>
        </div>
      )}
    </div>
  )
}

function BookmarkRow(props: {
  b: Bookmark
  canEdit: boolean
  busy: boolean
  onRemove: () => void
}) {
  const { b } = props
  return (
    <li className="bookmark-row">
      <div className="bookmark-photo">
        <CatalogPhotoImage url={b.photo_url} alt="" />
      </div>
      <div className="bookmark-text">
        {b.available ? (
          <Link to={`/providers/${b.provider_id}/items/${b.item_type_id}`}>
            <strong>{b.item_name}</strong>
          </Link>
        ) : (
          <>
            <strong>{b.item_name}</strong> <span className="badge">Unavailable</span>
          </>
        )}
        <br />
        <span className="muted">
          {b.provider_name} · <LendingTargetLabel target={b.lending_target as LendingTarget} />
        </span>
      </div>
      {props.canEdit && (
        <button
          type="button"
          onClick={props.onRemove}
          disabled={props.busy}
          aria-label={`Remove the bookmark for ${b.item_name}`}
        >
          Remove
        </button>
      )}
    </li>
  )
}

/** The Bookmark / Bookmarked toggle on an item's detail page. */
export function BookmarkButton({ itemTypeId }: { itemTypeId: number }) {
  const { activeOrg, canBorrow } = useActiveOrg()
  const orgId = activeOrg?.org.id
  const existing = useBookmarks(orgId, { itemTypeId })
  const add = useAddBookmark(orgId ?? 0)
  const remove = useRemoveBookmark(orgId ?? 0)
  const [error, setError] = useState<string | null>(null)
  if (!activeOrg || !existing.data) return null

  const saved = existing.data.items[0]
  const owner = activeOrg.org.kind === 'personal' ? 'you' : activeOrg.org.name
  if (!canBorrow) {
    return saved ? <span className="badge">Bookmarked by {owner}</span> : null
  }
  const busy = add.isPending || remove.isPending
  return (
    <span className="bookmark-toggle">
      <button
        type="button"
        aria-pressed={Boolean(saved)}
        disabled={busy}
        onClick={() => {
          setError(null)
          const onError = (e: unknown) => setError(bookmarkError(e))
          if (saved) remove.mutate(saved.id, { onError })
          else add.mutate(itemTypeId, { onError })
        }}
      >
        {saved ? '★ Bookmarked' : '☆ Bookmark'}
      </button>{' '}
      <span className="muted">for {owner}</span>
      {error && (
        <span className="error" role="alert">
          {' '}
          {error}
        </span>
      )}
    </span>
  )
}
