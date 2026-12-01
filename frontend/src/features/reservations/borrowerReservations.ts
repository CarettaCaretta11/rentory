import type { components } from '../../api/schema'

export type ReservationPage =
  components['schemas']['BorrowerReservationPage'] | components['schemas']['ViewerReservationPage']

export type BorrowerBooking = components['schemas']['BorrowerReservationDetail']

export type ReservationDetail = BorrowerBooking | components['schemas']['ViewerReservation']

export function hasBookingDetails(reservation: ReservationDetail): reservation is BorrowerBooking {
  return 'purpose' in reservation
}

export function reservationsPath(orgId: number, page: number) {
  return page > 1 ? `/reservations?org=${orgId}&page=${page}` : '/reservations'
}

export function reservationStatus(status: ReservationDetail['status']) {
  return status[0].toUpperCase() + status.slice(1).replaceAll('_', ' ')
}
