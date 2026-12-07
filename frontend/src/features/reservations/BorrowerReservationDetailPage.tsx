import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useParams } from 'react-router'
import { api, ApiError } from '../../api/client'
import { usePolling } from '../../api/usePolling'
import { formatKst } from '../orgs/applications'
import { BrowseIcon } from '../catalog/BrowseCatalogFields'
import { orgKey, useActiveOrg } from '../orgs/orgScope'
import CancelReservationDialog from './CancelReservationDialog'
import {
  hasBookingDetails,
  reservationsPath,
  type BorrowerBooking,
  type ReservationDetail,
} from './borrowerReservations'
import PersonInChargeControl from './PersonInChargeControl'
import ReservationStatusPill from './ReservationStatusPill'
import ReservationImpactNotice from './ReservationImpactNotice'
import './BorrowerReservations.css'

function KstTime({ value }: { value: string }) {
  return <time dateTime={value}>{formatKst(value)} KST</time>
}

function BookingDetails({
  reservation,
  orgId,
  path,
}: {
  reservation: BorrowerBooking
  orgId: number
  path: string
}) {
  const counter = reservation.counter_at_booking
  return (
    <section className="card borrower-reservation-details" aria-labelledby="booking-details">
      <h2 id="booking-details">Booking details</h2>
      <dl>
        <dt>Purpose</dt>
        <dd>{reservation.purpose}</dd>
        <dt>Person in charge</dt>
        <dd>
          {reservation.person_in_charge_name ?? 'Unavailable'}{' '}
          <PersonInChargeControl orgId={orgId} path={path} reservation={reservation} />
        </dd>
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
  const { activeOrg, canBorrow, isPending, role } = useActiveOrg()
  const { reservationRef } = useParams()
  const { state } = useLocation()
  const orgId = activeOrg?.org.id
  const backPage = state?.orgId === orgId && Number.isSafeInteger(state?.page) ? state.page : 1

  if (orgId === undefined || !reservationRef) {
    return (
      <p role="status">{isPending ? 'Loading reservation…' : 'No active borrower organization.'}</p>
    )
  }

  return (
    <ReservationDetails
      key={`${orgId}:${role}:${reservationRef}`}
      orgId={orgId}
      role={role}
      canBorrow={canBorrow}
      reservationRef={reservationRef}
      backPage={backPage}
    />
  )
}

function ReservationDetails({
  orgId,
  role,
  canBorrow,
  reservationRef,
  backPage,
}: {
  orgId: number
  role: ReturnType<typeof useActiveOrg>['role']
  canBorrow: boolean
  reservationRef: string
  backPage: number
}) {
  const queryClient = useQueryClient()
  const prefix = orgKey(orgId, 'borrower-reservation')
  const key = orgKey(orgId, 'borrower-reservation', role, reservationRef)
  const path = `/orgs/${orgId}/reservations/${encodeURIComponent(reservationRef)}`
  const reservation = usePolling<ReservationDetail>(key, path)
  const [confirmation, setConfirmation] = useState<BorrowerBooking | null>(null)
  const [cancelled, setCancelled] = useState(false)
  const submitting = useRef(false)
  const result = useRef<HTMLParagraphElement>(null)
  const cancellation = useMutation({
    mutationFn: () => api.post<BorrowerBooking>(`${path}/cancel`),
    onSuccess: async (updated) => {
      await queryClient.cancelQueries({ queryKey: prefix })
      // The org switcher removes old keys. Avoid recreating a removed entry after a late response.
      queryClient.setQueryData<ReservationDetail>(key, (current) => (current ? updated : undefined))
      void queryClient.invalidateQueries({ queryKey: prefix })
      void queryClient.invalidateQueries({ queryKey: orgKey(orgId, 'borrower-reservations') })
      void queryClient.invalidateQueries({ queryKey: ['catalog-browse', 'items'] })
      void queryClient.invalidateQueries({ queryKey: ['catalog-browse', 'item'] })
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        void queryClient.invalidateQueries({ queryKey: prefix })
      }
    },
  })
  const readStatus = reservation.error instanceof ApiError ? reservation.error.status : null
  const writeStatus = cancellation.error instanceof ApiError ? cancellation.error.status : null
  const sessionExpired = readStatus === 401 || writeStatus === 401
  useEffect(() => {
    if (sessionExpired) void queryClient.invalidateQueries({ queryKey: ['me'], exact: true })
  }, [sessionExpired, queryClient])
  useEffect(() => {
    if (cancelled) result.current?.focus()
  }, [cancelled])

  const notFound = readStatus === 404
  const booking = sessionExpired || readStatus === 403 || notFound ? null : reservation.data
  const borrowable = booking && canBorrow && hasBookingDetails(booking) ? booking : null
  const canReturn =
    borrowable !== null &&
    (borrowable.status === 'on_loan' || borrowable.status === 'partially_returned')

  function confirmCancellation() {
    if (submitting.current) return
    submitting.current = true
    cancellation.mutate(undefined, {
      onSuccess: () => {
        setConfirmation(null)
        setCancelled(true)
      },
      onSettled: () => {
        submitting.current = false
      },
    })
  }

  // Add borrower actions and lifecycle sections alongside the summary as they become available.
  return (
    <section className="borrower-reservations">
      <Link
        className="borrower-reservation-link borrower-reservation-back"
        to={reservationsPath(orgId, backPage)}
      >
        <BrowseIcon name="left" />
        My reservations
      </Link>
      <header className="borrower-reservation-heading">
        <h1>{booking ? `Reservation ${booking.number}` : 'Reservation details'}</h1>
        {booking && <ReservationStatusPill status={booking.status} />}
      </header>
      {reservation.isPending && <p role="status">Loading reservation…</p>}
      {cancelled && (
        <p ref={result} tabIndex={-1} role="status">
          Reservation cancelled. The reserved units were released.
        </p>
      )}
      {reservation.isError && !booking && (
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
          {borrowable?.impact && (
            <section aria-label="Reservation impact">
              <ReservationImpactNotice
                warning={borrowable.impact}
                startAt={booking.start_at}
                endAt={booking.end_at}
                borrower
              />
            </section>
          )}
          <section
            className="card borrower-reservation-details"
            aria-labelledby="reservation-summary"
          >
            <h2 id="reservation-summary">Reservation summary</h2>
            <dl>
              <dt>Item</dt>
              <dd className="borrower-reservation-item">{booking.item_name}</dd>
              <dt>Provider</dt>
              <dd className="borrower-reservation-provider">
                <BrowseIcon name="building" /> <span>{booking.provider_name}</span>
              </dd>
              <dt>Quantity</dt>
              <dd>
                {booking.quantity} {booking.quantity === 1 ? 'unit' : 'units'}
              </dd>
              <dt>Scheduled pickup</dt>
              <dd>
                <KstTime value={booking.start_at} />
              </dd>
              <dt>Scheduled return</dt>
              <dd>
                <KstTime value={booking.end_at} />
              </dd>
            </dl>
          </section>
          {borrowable && <BookingDetails reservation={borrowable} orgId={orgId} path={path} />}
          {(borrowable?.can_cancel || canReturn) && (
            <section className="borrower-reservation-actions" aria-label="Borrower actions">
              {canReturn && (
                <Link
                  className="borrower-action-button borrower-return-action"
                  to={`/reservations/${borrowable.id}/return`}
                >
                  Return items
                </Link>
              )}
              {borrowable?.can_cancel && (
                <button
                  type="button"
                  className="borrower-action-button borrower-cancel-trigger"
                  onClick={() => {
                    cancellation.reset()
                    setConfirmation(borrowable)
                  }}
                >
                  Cancel reservation
                </button>
              )}
            </section>
          )}
        </>
      )}
      {confirmation && canBorrow && !sessionExpired && readStatus !== 403 && !notFound && (
        <CancelReservationDialog
          booking={confirmation}
          pending={cancellation.isPending}
          error={cancellation.error}
          onClose={() => setConfirmation(null)}
          onConfirm={confirmCancellation}
        />
      )}
    </section>
  )
}
