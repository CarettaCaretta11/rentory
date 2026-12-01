import { useQuery } from '@tanstack/react-query'
import { Link, useLocation, useParams } from 'react-router'
import { api, ApiError } from '../../api/client'
import { formatKst } from '../orgs/applications'
import { orgKey, useActiveOrg } from '../orgs/orgScope'
import {
  hasBookingDetails,
  reservationsPath,
  reservationStatus,
  type BorrowerBooking,
  type ReservationDetail,
} from './borrowerReservations'
import './BorrowerReservations.css'

function KstTime({ value }: { value: string }) {
  return <time dateTime={value}>{formatKst(value)} KST</time>
}

function BookingDetails({ reservation }: { reservation: BorrowerBooking }) {
  const counter = reservation.counter_at_booking
  return (
    <section className="card borrower-reservation-details" aria-labelledby="booking-details">
      <h2 id="booking-details">Booking details</h2>
      <dl>
        <dt>Purpose</dt>
        <dd>{reservation.purpose}</dd>
        <dt>Person in charge</dt>
        <dd>{reservation.person_in_charge_name ?? 'Unavailable'}</dd>
        <dt>Approval deadline</dt>
        <dd>
          <KstTime value={reservation.approval_deadline} />
        </dd>
        <dt>Pickup deadline</dt>
        <dd>
          <KstTime value={reservation.pickup_deadline} />
        </dd>
        <dt>Counter at booking</dt>
        <dd>
          {counter ? (
            <>
              {counter.place_name}
              <br />
              {counter.location_guidance}
            </>
          ) : (
            'Unavailable'
          )}
        </dd>
      </dl>
    </section>
  )
}

export default function BorrowerReservationDetailPage() {
  const { activeOrg, canBorrow, isPending } = useActiveOrg()
  const { reservationRef } = useParams()
  const { state } = useLocation()
  const orgId = activeOrg?.org.id
  const backPage = state?.orgId === orgId && Number.isSafeInteger(state?.page) ? state.page : 1
  const reservation = useQuery({
    queryKey: orgKey(orgId ?? 0, 'borrower-reservation', activeOrg?.role, reservationRef),
    enabled: orgId !== undefined && Boolean(reservationRef),
    queryFn: ({ signal }) =>
      api.get<ReservationDetail>(
        `/orgs/${orgId}/reservations/${encodeURIComponent(reservationRef ?? '')}`,
        { signal },
      ),
  })
  const notFound = reservation.error instanceof ApiError && reservation.error.status === 404
  const booking = reservation.isSuccess ? reservation.data : null

  // Add borrower actions and lifecycle sections alongside the summary as they become available.
  return (
    <section className="borrower-reservations">
      <Link to={orgId === undefined ? '/reservations' : reservationsPath(orgId, backPage)}>
        ← My reservations
      </Link>
      <header>
        <h1>{booking ? `Reservation ${booking.number}` : 'Reservation details'}</h1>
        {booking && <span className="badge">{reservationStatus(booking.status)}</span>}
      </header>
      {(isPending || (activeOrg && reservation.isPending)) && (
        <p role="status">Loading reservation…</p>
      )}
      {!isPending && !activeOrg && <p>No active borrower organization.</p>}
      {reservation.isError && (
        <div>
          <p role="alert" className="error">
            {notFound
              ? 'Reservation not found for this organization.'
              : 'Could not load the reservation.'}
          </p>
          {!notFound && (
            <button type="button" onClick={() => void reservation.refetch()}>
              Try again
            </button>
          )}
        </div>
      )}
      {booking && (
        <>
          <section
            className="card borrower-reservation-details"
            aria-labelledby="reservation-summary"
          >
            <h2 id="reservation-summary">Reservation summary</h2>
            <dl>
              <dt>Provider</dt>
              <dd>{booking.provider_name}</dd>
              <dt>Item</dt>
              <dd>{booking.item_name}</dd>
              <dt>Pickup</dt>
              <dd>
                <KstTime value={booking.start_at} />
              </dd>
              <dt>Return</dt>
              <dd>
                <KstTime value={booking.end_at} />
              </dd>
              <dt>Quantity</dt>
              <dd>{booking.quantity}</dd>
            </dl>
          </section>
          {canBorrow && hasBookingDetails(booking) && <BookingDetails reservation={booking} />}
        </>
      )}
    </section>
  )
}
