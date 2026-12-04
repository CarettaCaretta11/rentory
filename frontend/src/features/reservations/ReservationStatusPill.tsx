import type { ReservationDetail } from './borrowerReservations'

export default function ReservationStatusPill({ status }: { status: ReservationDetail['status'] }) {
  const label = status[0].toUpperCase() + status.slice(1).replaceAll('_', ' ')
  return (
    <span className="borrower-reservation-status" data-status={status}>
      {label}
    </span>
  )
}
