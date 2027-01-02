import { paths, type Booking } from '../api'
import { useLiveFeed } from '../hooks/useLiveFeed'
import { bookingFeed, isFinal } from '../lib/bookings'
import { formatInr, sentence } from '../lib/format'
import { LiveBadge } from './LiveBadge'

/** The booking's outcome, live: the saga finishes in the background after the 201. */
export function BookingStatus({ booking: created }: { booking: Booking }) {
  const feed = useLiveFeed(
    paths.bookingUpdates(created.booking_id),
    paths.booking(created.booking_id),
    'booking',
    bookingFeed,
    isFinal,
  )
  const booking = feed.state ?? created
  return (
    <div className={`booking ${booking.status.toLowerCase()}`} aria-live="polite">
      {booking.status === 'CONFIRMED' && (
        <>
          <h3>Booked</h3>
          <p>
            Ticket number <b className="mono">{booking.ticket_no}</b>
          </p>
        </>
      )}
      {booking.status === 'CANCELLED' && (
        <>
          <h3>Not booked</h3>
          <p>{sentence(booking.cancel_reason ?? 'cancelled')}. Nothing was charged, and the seats are free again.</p>
        </>
      )}
      {!isFinal(booking) && (
        <>
          <h3>
            <span className="spinner" aria-hidden="true" /> Confirming <LiveBadge live={feed.live} />
          </h3>
          <p>The payment is authorized, then the ticket issued, then the payment captured.</p>
        </>
      )}
      <dl>
        <dt>Booking</dt>
        <dd className="mono">{booking.booking_id}</dd>
        <dt>Passenger</dt>
        <dd>{booking.passenger_name}</dd>
        <dt>Flight, seats</dt>
        <dd>
          {booking.flight_id}, {booking.seats.join(', ')}
        </dd>
        <dt>Total</dt>
        <dd>{formatInr(booking.total_inr)}</dd>
      </dl>
      {feed.error && <p className="error">{feed.error}</p>}
    </div>
  )
}
