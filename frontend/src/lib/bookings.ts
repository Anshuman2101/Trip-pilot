import type { Booking, BookingStatus } from '../api'
import { feedReducer } from './live'

/** What `/live/bookings/{id}` sends as `event: booking`: the saga's outcome. */
export interface BookingChange {
  status: BookingStatus
  ticket_no?: string
  cancel_reason?: string
}

export const isFinal = (booking: Booking) => booking.status === 'CONFIRMED' || booking.status === 'CANCELLED'

export const bookingFeed = feedReducer<Booking, BookingChange>((booking, change) => ({ ...booking, ...change }))
