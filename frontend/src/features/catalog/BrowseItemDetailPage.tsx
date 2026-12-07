import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router'
import { ApiError, api } from '../../api/client'
import type { components } from '../../api/schema'
import { useActiveOrg, useSelectedProvider } from '../orgs'
import { BookmarkButton } from '../orgs/BookmarksPage'
import ReservationRequest from '../reservations/ReservationRequest'
import {
  BrowseIcon,
  BrowseTagList,
  LendingTargetLabel,
  ProviderCounter,
} from './BrowseCatalogFields'
import BrowsePeriodPicker from './BrowsePeriodPicker'
import { CatalogPhotoImage, CatalogPhotoPreview } from './CatalogPhoto'
import './CatalogBrowse.css'

type Item = components['schemas']['BrowseItemDetail']
type Photo = components['schemas']['ItemTypePhotoOut']

export default function BrowseItemDetailPage() {
  const { providerId, itemId } = useParams()
  return (
    <BrowseItemDetail
      key={`${providerId}:${itemId}`}
      providerId={Number(providerId)}
      itemId={Number(itemId)}
    />
  )
}

function BrowseItemDetail({ providerId, itemId }: { providerId: number; itemId: number }) {
  const valid = [providerId, itemId].every((id) => Number.isSafeInteger(id) && id > 0)
  const location = useLocation()
  const [params, setParams] = useSearchParams()
  const { provider, select } = useSelectedProvider()
  const { activeOrg, canBorrow } = useActiveOrg()
  const [preview, setPreview] = useState<{
    photos: { url: string; label: string }[]
    index: number
  } | null>(null)
  const start = params.get('start')
  const end = params.get('end')
  const item = useQuery({
    queryKey: ['catalog-browse', 'item', providerId, itemId, start, end],
    queryFn: ({ signal }) => {
      const query = new URLSearchParams({ provider_id: String(providerId) })
      if (start !== null) query.set('start', start)
      if (end !== null) query.set('end', end)
      return api.get<Item>(`/items/${itemId}?${query}`, { signal })
    },
    enabled: valid,
    placeholderData: (previous) => previous,
  })
  const data = item.data?.provider_id === providerId ? item.data : undefined
  const photoQuery = useQuery({
    queryKey: ['catalog-browse', 'gallery', providerId, itemId],
    queryFn: ({ signal }) =>
      api.get<Photo[]>(`/providers/${providerId}/item-types/${itemId}/photos`, { signal }),
    enabled: Boolean(data),
  })
  const photos = (photoQuery.data ?? []).toSorted(
    (a, b) => Number(b.is_representative) - Number(a.is_representative),
  )

  useEffect(() => {
    if (data && (provider?.id !== providerId || provider.name !== data.provider_name)) {
      select({ id: providerId, name: data.provider_name })
    }
  }, [data, provider, providerId, select])

  const notFound =
    !valid ||
    (item.error instanceof ApiError && item.error.status === 404) ||
    (item.isSuccess && !data)
  const back =
    typeof location.state?.providerSearch === 'string' ? location.state.providerSearch : ''
  return (
    <section className="catalog-browse">
      <Link
        className="browse-back-link"
        to={valid ? { pathname: `/providers/${providerId}`, search: back } : '/providers'}
        state={{ directorySearch: location.state?.directorySearch }}
      >
        <BrowseIcon name="left" /> All items
      </Link>
      {notFound ? (
        <h1>Item not found</h1>
      ) : (
        <div className="browse-item-layout">
          <div className="browse-item-main">
            {item.isPending && <p role="status">Loading item…</p>}
            {item.isError && (
              <p role="alert">
                Could not load the item. Check the period or return to the provider.
              </p>
            )}
            {data && (
              <>
                <header className="browse-directory-heading">
                  <h1>{data.name}</h1>
                  <p className="muted">
                    {data.provider_name} · {data.category.name}
                  </p>
                  <BookmarkButton itemTypeId={data.id} />
                </header>
                <div className="browse-detail-grid">
                  <section className="card browse-detail-section" aria-label="Item photos">
                    <h2>Photos</h2>
                    {photoQuery.isPending && <p role="status">Loading photos…</p>}
                    {photoQuery.isError && (
                      <p role="alert">Could not load photos. Refresh to try again.</p>
                    )}
                    {photos.length > 0 ? (
                      <ul className="catalog-photo-list">
                        {photos.map((photo, index) => (
                          <li key={photo.id}>
                            <button
                              type="button"
                              className="catalog-item-photo-button"
                              aria-label={`Preview ${photo.is_representative ? 'cover photo' : `photo ${index + 1}`}`}
                              aria-haspopup="dialog"
                              onClick={() =>
                                setPreview({
                                  index,
                                  photos: photos.map((entry, position) => ({
                                    url: entry.content_url,
                                    label: entry.is_representative
                                      ? `Cover photo for ${data.name}`
                                      : `${data.name}, photo ${position + 1}`,
                                  })),
                                })
                              }
                            >
                              <CatalogPhotoImage
                                url={photo.content_url.replace(/(?=\?|$)/, '/thumbnail')}
                                alt=""
                              />
                            </button>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <div className="browse-detail-placeholder">
                        <CatalogPhotoImage
                          url={data.representative_thumbnail_url}
                          alt={
                            data.representative_thumbnail_url
                              ? 'Cover photo'
                              : 'No photos available'
                          }
                        />
                      </div>
                    )}
                  </section>
                  <section className="card browse-detail-section" aria-label="Item information">
                    <h2>Details</h2>
                    <p className="browse-preserve-lines">{data.description}</p>
                    <h3>Precautions</h3>
                    <p className="browse-preserve-lines">
                      {data.precautions || 'No precautions listed.'}
                    </p>
                    <h3>Lending target</h3>
                    <p>
                      <LendingTargetLabel target={data.lending_target} />
                    </p>
                    <BrowseTagList tags={data.tags} />
                    <ProviderCounter counter={data.counter} />
                  </section>
                </div>
                <p className="browse-detail-quantity" role="status">
                  {item.isPlaceholderData ? (
                    'Checking availability…'
                  ) : (
                    <>
                      <strong>{data.quantity}</strong>{' '}
                      {data.quantity_basis === 'normal'
                        ? 'normal units'
                        : 'units available for this period'}
                    </>
                  )}
                </p>
              </>
            )}
          </div>
          <div className="browse-item-side">
            <BrowsePeriodPicker
              key={`${start}:${end}`}
              start={start}
              end={end}
              onPeriod={(from, to) =>
                setParams(from && to ? { start: from, end: to } : {}, { state: location.state })
              }
            />
            {data && activeOrg && canBorrow && (
              <ReservationRequest
                key={activeOrg.org.id}
                item={data}
                borrower={activeOrg.org}
                initialStart={start}
                initialEnd={end}
              />
            )}
          </div>
          {preview && (
            <CatalogPhotoPreview
              photos={preview.photos}
              initialIndex={preview.index}
              onClose={() => setPreview(null)}
            />
          )}
        </div>
      )}
    </section>
  )
}
