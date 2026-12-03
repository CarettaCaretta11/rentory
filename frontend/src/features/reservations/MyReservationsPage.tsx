import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { api } from '../../api/client'
import { BrowsePagination } from '../catalog/BrowseCatalogFields'
import { formatKst } from '../orgs/applications'
import { orgKey, useActiveOrg } from '../orgs/orgScope'
import { reservationsPath, type ReservationPage } from './borrowerReservations'
import ReservationStatusPill from './ReservationStatusPill'
import './BorrowerReservations.css'

export default function MyReservationsPage() {
  const { activeOrg, isPending } = useActiveOrg()
  const orgId = activeOrg?.org.id
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const requestedPage = Number(params.get('page'))
  const page =
    params.get('org') === String(orgId) && Number.isSafeInteger(requestedPage) && requestedPage > 0
      ? requestedPage
      : 1
  const reservations = useQuery({
    queryKey: orgKey(orgId ?? 0, 'borrower-reservations', activeOrg?.role, page),
    enabled: orgId !== undefined,
    queryFn: ({ signal }) =>
      api.get<ReservationPage>(`/orgs/${orgId}/reservations?page=${page}`, { signal }),
  })

  return (
    <section className="borrower-reservations">
      <header>
        <h1>My reservations</h1>
        {activeOrg && <p className="muted">{activeOrg.org.name}</p>}
      </header>
      {(isPending || (activeOrg && reservations.isPending)) && (
        <p role="status">Loading reservations…</p>
      )}
      {!isPending && !activeOrg && <p>No active borrower organization.</p>}
      {reservations.isError && (
        <div>
          <p role="alert" className="error">
            Could not load reservations.
          </p>
          <button type="button" onClick={() => void reservations.refetch()}>
            Try again
          </button>
        </div>
      )}
      {orgId !== undefined && reservations.isSuccess && (
        <>
          {reservations.data.items.length === 0 ? (
            <p>
              {page === 1
                ? 'This organization has no reservations yet.'
                : 'No reservations on this page.'}
            </p>
          ) : (
            <div className="catalog-table-wrap card borrower-reservation-table">
              <table className="catalog-table asset-table">
                <thead>
                  <tr>
                    <th scope="col">Reservation</th>
                    <th scope="col">Provider</th>
                    <th scope="col">Item</th>
                    <th scope="col">Period (KST)</th>
                    <th scope="col">Quantity</th>
                    <th scope="col">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {reservations.data.items.map((row) => (
                    <tr key={row.number}>
                      <th scope="row">
                        <Link
                          className="borrower-reservation-link"
                          to={`/reservations/${encodeURIComponent(row.number)}`}
                          state={{ orgId, page }}
                        >
                          {row.number}
                        </Link>
                      </th>
                      <td>{row.provider_name}</td>
                      <td className="borrower-reservation-item">{row.item_name}</td>
                      <td>
                        <div className="borrower-reservation-period">
                          <span>From</span>
                          <time dateTime={row.start_at}>{formatKst(row.start_at)}</time>
                          <span>To</span>
                          <time dateTime={row.end_at}>{formatKst(row.end_at)}</time>
                        </div>
                      </td>
                      <td>{row.quantity}</td>
                      <td>
                        <ReservationStatusPill status={row.status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <BrowsePagination
            {...reservations.data}
            onPage={(next) => navigate(reservationsPath(orgId, next))}
          />
        </>
      )}
    </section>
  )
}
