import type { Flight } from '../api'
import { clockTime, duration, formatInr, scheduleDay } from '../lib/format'

export function FlightList({ flights, onPick }: { flights: Flight[]; onPick: (flight: Flight) => void }) {
  if (flights.length === 0) {
    return <p className="hint">No flights that day. The schedule covers the next 14 days.</p>
  }
  const sorted = [...flights].sort((a, b) => a.departs_at.localeCompare(b.departs_at))
  return (
    <>
      <h3 className="results-title">
        {sorted[0].origin} → {sorted[0].destination} · {scheduleDay(sorted[0].departs_at)}
      </h3>
      <ul className="flights">
        {sorted.map((flight) => (
          <li key={flight.flight_id}>
            <button
              type="button"
              className="flight"
              disabled={flight.seats_left === 0}
              onClick={() => onPick(flight)}
            >
              <span>
                <b>
                  {clockTime(flight.departs_at)} – {clockTime(flight.arrives_at)}
                </b>
                <small>{duration(flight.departs_at, flight.arrives_at)}</small>
              </span>
              <span>
                {flight.airline}
                <small>
                  {flight.flight_no} · {flight.aircraft}
                </small>
              </span>
              <span className="muted">{flight.seats_left} seats left</span>
              <span className="fare">{formatInr(flight.fare_inr)}</span>
            </button>
          </li>
        ))}
      </ul>
    </>
  )
}
