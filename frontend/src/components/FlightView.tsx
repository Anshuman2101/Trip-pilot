import { useRef, useState } from 'react'
import { api, ApiError, errorText, newIdempotencyKey, paths, type Booking, type Flight, type Hold } from '../api'
import { useLiveFeed } from '../hooks/useLiveFeed'
import { useNow } from '../hooks/useNow'
import { clockTime, formatInr, scheduleDay } from '../lib/format'
import { freeExpiredHolds, MAX_SEATS, seatMapFeed } from '../lib/seats'
import { Checkout } from './Checkout'
import { LiveBadge } from './LiveBadge'
import { SeatMap } from './SeatMap'

interface Props {
  flight: Flight
  hold: Hold | null
  onBack: () => void
  onHeld: (hold: Hold) => void
  onHoldEnded: () => void
  onBooked: (booking: Booking) => void
}

/** One flight's live seat map: pick seats, hold them, then check out. */
export function FlightView({ flight, hold, onBack, onHeld, onHoldEnded, onBooked }: Props) {
  const feed = useLiveFeed(paths.flightUpdates(flight.flight_id), paths.seatMap(flight.flight_id), 'seats', seatMapFeed)
  const now = useNow()
  const [selected, setSelected] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const holdKey = useRef<string | null>(null)

  const seats = feed.state === null ? null : freeExpiredHolds(feed.state.seats, now)
  const free = new Set(seats?.filter((seat) => seat.status === 'free').map((seat) => seat.seat_no))
  const picked = selected.filter((seatNo) => free.has(seatNo))
  const taken = seats === null ? [] : selected.filter((seatNo) => !free.has(seatNo)) // by someone else, just now

  function toggle(seatNo: string) {
    holdKey.current = null // another selection is another action
    setError(null)
    setSelected((current) => {
      if (current.includes(seatNo)) return current.filter((s) => s !== seatNo)
      return current.length < MAX_SEATS ? [...current, seatNo] : current
    })
  }

  async function holdSeats() {
    setBusy(true)
    setError(null)
    const key = (holdKey.current ??= newIdempotencyKey())
    try {
      const newHold = await api.hold(flight.flight_id, picked, key)
      holdKey.current = null
      setSelected([])
      onHeld(newHold)
    } catch (e) {
      if (e instanceof ApiError && e.status < 500) holdKey.current = null
      setError(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div>
      <div className="flight-head">
        <button
          type="button"
          className="link"
          disabled={hold !== null}
          title={hold ? 'Book or release your seats first' : undefined}
          onClick={onBack}
        >
          ← Flights
        </button>
        <span className="route">
          <b>
            {flight.origin} → {flight.destination}
          </b>{' '}
          · {flight.airline} {flight.flight_no} · {scheduleDay(flight.departs_at)}, {clockTime(flight.departs_at)}
        </span>
        <LiveBadge live={feed.live} />
      </div>
      {feed.error && <p className="error">{feed.error}</p>}
      {seats === null ? (
        <p className="hint">Loading the seat map…</p>
      ) : (
        <>
          <p className="hint">
            {free.size} of {seats.length} seats free · {formatInr(flight.fare_inr)} per seat
          </p>
          <SeatMap
            seats={seats}
            selected={hold ? [] : picked}
            mine={hold?.seats ?? []}
            now={now}
            onToggle={hold ? undefined : toggle}
          />
          <ul className="legend" aria-hidden="true">
            <li>
              <span className="seat free" /> Free
            </li>
            <li>
              <span className="seat selected" /> Your pick
            </li>
            <li>
              <span className="seat mine" /> Held by you
            </li>
            <li>
              <span className="seat held" /> Held by others
            </li>
            <li>
              <span className="seat booked" /> Booked
            </li>
          </ul>
        </>
      )}
      {hold ? (
        <Checkout flight={flight} hold={hold} now={now} onBooked={onBooked} onEnded={onHoldEnded} />
      ) : (
        <>
          {taken.length > 0 && (
            <p className="warning">
              {taken.join(', ')} {taken.length === 1 ? 'was' : 'were'} just taken by another traveller.{' '}
              <button type="button" className="link" onClick={() => setSelected(picked)}>
                OK
              </button>
            </p>
          )}
          <div className="actionbar">
            <span>
              {picked.length === 0 ? (
                `Pick up to ${MAX_SEATS} seats.`
              ) : (
                <>
                  <b>{picked.join(', ')}</b> · {formatInr(flight.fare_inr * picked.length)}
                </>
              )}
            </span>
            <button type="button" className="primary" disabled={busy || picked.length === 0} onClick={holdSeats}>
              {busy ? 'Holding…' : 'Hold seats'}
            </button>
          </div>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
        </>
      )}
    </div>
  )
}
