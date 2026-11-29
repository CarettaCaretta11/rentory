import { useQuery } from '@tanstack/react-query'
import { useCallback } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router'
import { api } from '../../api/client'
import type { components } from '../../api/schema'
import {
  BrowseIcon,
  BrowsePagination,
  BrowseSearchField,
  ProviderCounter,
} from './BrowseCatalogFields'
import './CatalogBrowse.css'

type ProviderPage = components['schemas']['CatalogPage_BrowseProvider_']

export default function ProvidersPage() {
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const q = params.get('q') ?? ''
  const page = params.get('page') ?? '1'
  const providers = useQuery({
    queryKey: ['catalog-browse', 'providers', q, page],
    queryFn: ({ signal }) =>
      api.get<ProviderPage>(`/providers?${new URLSearchParams({ q, page })}`, { signal }),
  })

  const updateQuery = useCallback(
    (next: string) => {
      setParams(next ? { q: next } : {}, { replace: true })
    },
    [setParams],
  )

  function updatePage(next: number) {
    const search = new URLSearchParams(params)
    search.set('page', String(next))
    setParams(search)
  }

  return (
    <section className="catalog-browse">
      <div className="browse-directory-heading">
        <h1>Providers</h1>
        <p className="muted">Find a provider and explore the items it lends.</p>
      </div>
      <BrowseSearchField label="Search providers" query={q} onQuery={updateQuery} />
      {providers.isPending && <p role="status">Loading providers…</p>}
      {providers.isError && (
        <p role="alert">Could not load providers. Try a different search or refresh.</p>
      )}
      {providers.data && (
        <>
          {providers.data.total === 0 && <p>No providers match your search.</p>}
          <ul className="browse-provider-grid">
            {providers.data.items.map((provider) => (
              <li key={provider.id}>
                <Link
                  className="card browse-provider-card"
                  to={`/providers/${provider.id}`}
                  state={{ directorySearch: location.search }}
                >
                  <span className="browse-provider-visual">
                    <BrowseIcon name="building" />
                  </span>
                  <div className="browse-provider-card-body">
                    <h2>{provider.name}</h2>
                    {provider.description && <p className="muted">{provider.description}</p>}
                    <ProviderCounter counter={provider.counter} />
                    <span className="browse-card-action">
                      Browse items <BrowseIcon name="right" />
                    </span>
                  </div>
                </Link>
              </li>
            ))}
          </ul>
          <BrowsePagination {...providers.data} onPage={updatePage} />
        </>
      )}
    </section>
  )
}
