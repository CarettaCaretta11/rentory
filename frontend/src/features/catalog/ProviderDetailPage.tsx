import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router'
import { ApiError, api } from '../../api/client'
import type { components } from '../../api/schema'
import { useSelectedProvider } from '../orgs'
import {
  BrowseIcon,
  BrowsePagination,
  BrowseSearchField,
  BrowseTagFilter,
  BrowseTagList,
  LendingTargetLabel,
  ProviderCounter,
} from './BrowseCatalogFields'
import { CatalogPhotoImage } from './CatalogPhoto'
import BrowsePeriodPicker from './BrowsePeriodPicker'
import './CatalogBrowse.css'

type Provider = components['schemas']['BrowseProviderDetail']
type ItemsPage = components['schemas']['CatalogPage_BrowseItem_']

export default function ProviderDetailPage() {
  const location = useLocation()
  const { providerId } = useParams()
  const id = Number(providerId)
  const validId = Number.isSafeInteger(id) && id > 0
  const [params, setParams] = useSearchParams()
  const { provider: selected, select } = useSelectedProvider()
  const provider = useQuery({
    queryKey: ['catalog-browse', 'provider', id],
    queryFn: ({ signal }) => api.get<Provider>(`/providers/${id}`, { signal }),
    enabled: validId,
  })
  const filters = new URLSearchParams(params)
  const page = filters.get('page') ?? '1'
  filters.delete('page')
  const requestedTags = filters.getAll('tag')
  const publicTags = new Set(provider.data?.tags.map((tag) => String(tag.id)))
  const selectedTags = [...new Set(requestedTags)].filter((id) => publicTags.has(id)).slice(0, 10)
  const category = filters.get('category')
  const invalidCategory =
    category !== null && !provider.data?.categories.some((row) => String(row.id) === category)
  const filtersNeedCleanup =
    provider.isSuccess && (invalidCategory || requestedTags.length !== selectedTags.length)
  const items = useQuery({
    queryKey: ['catalog-browse', 'items', id, filters.toString(), page],
    queryFn: ({ signal }) => {
      const query = new URLSearchParams(filters)
      query.set('page', page)
      return api.get<ItemsPage>(`/providers/${id}/items?${query}`, { signal })
    },
    enabled: validId && provider.isSuccess && !filtersNeedCleanup,
  })

  useEffect(() => {
    if (provider.data && (selected?.id !== id || selected.name !== provider.data.name)) {
      select({ id, name: provider.data.name })
    }
  }, [id, provider.data, select, selected])

  const updateTags = useCallback(
    (next: string[]) => {
      const search = new URLSearchParams(params)
      search.delete('tag')
      for (const tag of next) search.append('tag', tag)
      search.delete('page')
      setParams(search, { state: location.state })
    },
    [location.state, params, setParams],
  )

  useEffect(() => {
    if (!filtersNeedCleanup) return
    const search = new URLSearchParams(params)
    search.delete('tag')
    for (const tag of selectedTags) search.append('tag', tag)
    if (invalidCategory) search.delete('category')
    search.delete('page')
    setParams(search, { replace: true, state: location.state })
  }, [filtersNeedCleanup, invalidCategory, location.state, params, selectedTags, setParams])

  const updateFilter = useCallback(
    (name: 'q' | 'category' | 'target' | 'sort', value: string) => {
      const search = new URLSearchParams(params)
      if (value) search.set(name, value)
      else search.delete(name)
      search.delete('page')
      setParams(search, { replace: name === 'q', state: location.state })
    },
    [location.state, params, setParams],
  )
  const updateQuery = useCallback((next: string) => updateFilter('q', next), [updateFilter])
  const directorySearch =
    typeof location.state?.directorySearch === 'string' ? location.state.directorySearch : ''

  const notFound = !validId || (provider.error instanceof ApiError && provider.error.status === 404)

  return (
    <section className="catalog-browse">
      <Link className="browse-back-link" to={{ pathname: '/providers', search: directorySearch }}>
        <BrowseIcon name="left" /> All providers
      </Link>
      {notFound ? (
        <h1>Provider not found</h1>
      ) : provider.isPending ? (
        <p role="status">Loading provider…</p>
      ) : provider.isError ? (
        <p role="alert">Could not load the provider.</p>
      ) : (
        provider.data && (
          <>
            <div className="card browse-provider-intro">
              <div className="browse-provider-identity">
                <span className="browse-provider-icon">
                  <BrowseIcon name="building" />
                </span>
                <div>
                  <h1>{provider.data.name}</h1>
                  {provider.data.description && (
                    <p className="muted">{provider.data.description}</p>
                  )}
                </div>
              </div>
              <ProviderCounter counter={provider.data.counter} />
            </div>
            <div className="browse-items-heading">
              <h2>Items</h2>
              <BrowseSearchField
                key={id}
                label="Search items"
                query={filters.get('q') ?? ''}
                onQuery={updateQuery}
              />
            </div>
            <div
              className="card browse-search browse-item-filters"
              role="group"
              aria-label="Item filters"
            >
              <label>
                Category
                <select
                  name="category"
                  aria-label="Category"
                  value={filters.get('category') ?? ''}
                  onChange={(event) => updateFilter('category', event.target.value)}
                >
                  <option value="">All categories</option>
                  {provider.data.categories.map((category) => (
                    <option key={category.id} value={category.id}>
                      {category.name}
                    </option>
                  ))}
                </select>
              </label>
              <BrowseTagFilter
                key={id}
                tags={provider.data.tags}
                selected={selectedTags}
                onChange={updateTags}
              />
              <label>
                Lending target
                <select
                  name="target"
                  aria-label="Lending target"
                  value={filters.get('target') ?? ''}
                  onChange={(event) => updateFilter('target', event.target.value)}
                >
                  <option value="">All targets</option>
                  <option value="individual">Individuals</option>
                  <option value="organization">Organizations</option>
                </select>
              </label>
              <label>
                Sort by
                <select
                  name="sort"
                  aria-label="Sort by"
                  value={filters.get('sort') ?? ''}
                  onChange={(event) => updateFilter('sort', event.target.value)}
                >
                  <option value="">Name</option>
                  <option value="newest">Newest first</option>
                </select>
              </label>
              {filters.size > 0 && (
                <div className="browse-clear-filters">
                  <Link to={`/providers/${id}`} state={location.state}>
                    Clear filters
                  </Link>
                </div>
              )}
            </div>
            <BrowsePeriodPicker
              key={`${id}:${filters.get('start')}:${filters.get('end')}`}
              start={filters.get('start')}
              end={filters.get('end')}
              onPeriod={(start, end) => {
                const next = new URLSearchParams(params)
                next.delete('page')
                if (start && end) {
                  next.set('start', start)
                  next.set('end', end)
                } else {
                  next.delete('start')
                  next.delete('end')
                }
                setParams(next, { state: location.state })
              }}
            />
            {items.isPending && <p role="status">Loading items…</p>}
            {items.isError && (
              <p role="alert">Could not load items. Check the filters and try again.</p>
            )}
            {items.data && (
              <>
                {items.data.items.length === 0 && <p>No items match this page and filters.</p>}
                <ul className="catalog-item-grid">
                  {items.data.items.map((item) => (
                    <li className="catalog-item-card" key={item.id}>
                      <Link
                        className="browse-item-card-link"
                        to={{
                          pathname: `/providers/${id}/items/${item.id}`,
                          search: new URLSearchParams(
                            [...params].filter(([key]) => key === 'start' || key === 'end'),
                          ).toString(),
                        }}
                        state={{ directorySearch, providerSearch: location.search }}
                      >
                        <div className="catalog-item-photo-button">
                          <CatalogPhotoImage url={item.representative_thumbnail_url} alt="" />
                        </div>
                        <div className="browse-item-details">
                          <h3>{item.name}</h3>
                          <p>{item.category.name}</p>
                          <p>
                            <LendingTargetLabel target={item.lending_target} />
                          </p>
                          <BrowseTagList tags={item.tags} limit={3} />
                          <p>
                            {item.quantity}{' '}
                            {item.quantity_basis === 'normal' ? 'normal' : 'available'}{' '}
                            {item.quantity === 1 ? 'unit' : 'units'}
                          </p>
                        </div>
                      </Link>
                    </li>
                  ))}
                </ul>
                <BrowsePagination
                  {...items.data}
                  onPage={(next) => {
                    const search = new URLSearchParams(filters)
                    search.set('page', String(next))
                    setParams(search, { state: location.state })
                  }}
                />
              </>
            )}
          </>
        )
      )}
    </section>
  )
}
