import { useEffect, useRef } from 'react'
import { ApiError } from '../../api/client'
import { formatKst } from '../orgs/applications'
import type { BorrowerBooking } from './borrowerReservations'

function cancellationMessage(error: Error) {
  if (error instanceof ApiError) {
    const detail = error.detail
    if (
      detail &&
      typeof detail === 'object' &&
      'message' in detail &&
      typeof detail.message === 'string'
    ) {
      return detail.message
    }
    if (error.status === 401) return 'Your session expired. Sign in again.'
    if (error.status === 403) return 'You no longer have permission to cancel this reservation.'
    if (error.status === 404) return 'This reservation could not be found for your organization.'
  }
  return 'Could not confirm cancellation. Try again or check the reservation status.'
}

export default function CancelReservationDialog({
  booking,
  pending,
  error,
  onClose,
  onConfirm,
}: {
  booking: BorrowerBooking
  pending: boolean
  error: Error | null
  onClose: () => void
  onConfirm: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = dialog.current
    if (el && !el.open) el.showModal()
  }, [])

  return (
    <dialog
      ref={dialog}
      className="borrower-cancel-dialog"
      aria-labelledby="borrower-cancel-title"
      aria-describedby="borrower-cancel-description"
      onClose={onClose}
      onCancel={(event) => {
        if (pending) event.preventDefault()
      }}
    >
      <h2 id="borrower-cancel-title">Cancel reservation?</h2>
      <p id="borrower-cancel-description">
        Cancellation cannot be undone. The reserved units will be released.
      </p>
      <dl>
        <dt>Reservation</dt>
        <dd>{booking.number}</dd>
        <dt>Item</dt>
        <dd>{booking.item_name}</dd>
        <dt>Quantity</dt>
        <dd>{booking.quantity}</dd>
        <dt>Period (KST)</dt>
        <dd>
          <time dateTime={booking.start_at}>{formatKst(booking.start_at)}</time>
          {' to '}
          <time dateTime={booking.end_at}>{formatKst(booking.end_at)}</time>
        </dd>
      </dl>
      {error && (
        <p className="error" role="alert">
          {cancellationMessage(error)}
        </p>
      )}
      <footer>
        <button
          type="button"
          className="borrower-action-button borrower-cancel-keep"
          autoFocus
          disabled={pending}
          onClick={() => dialog.current?.close()}
        >
          Keep reservation
        </button>
        <button
          type="button"
          className="borrower-action-button borrower-cancel-submit"
          disabled={
            pending || (error instanceof ApiError && [401, 403, 404, 409].includes(error.status))
          }
          onClick={onConfirm}
        >
          {pending ? 'Cancelling…' : 'Cancel reservation'}
        </button>
      </footer>
    </dialog>
  )
}
