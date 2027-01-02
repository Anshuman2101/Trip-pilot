import { useState } from 'react'
import type { Booking, Flight, Hold } from '../api'
import { BookingStatus } from './BookingStatus'
import { FlightList } from './FlightList'
import { FlightView } from './FlightView'
import { SearchForm } from './SearchForm'

type Stage =
  | { name: 'search' }
  | { name: 'flight'; flight: Flight; hold: Hold | null }
  | { name: 'booked'; booking: Booking }

/** Booking by hand: search, pick seats on the live seat map, hold them, pay, watch the outcome. */
export function BookingPanel() {
  const [results, setResults] = useState<Flight[] | null>(null)
  const [stage, setStage] = useState<Stage>({ name: 'search' })

  return (
    <section className="panel" aria-labelledby="booking-heading">
      <h2 id="booking-heading">Book a flight</h2>
      {stage.name === 'search' && (
        <>
          <SearchForm onResults={setResults} />
          {results && <FlightList flights={results} onPick={(flight) => setStage({ name: 'flight', flight, hold: null })} />}
        </>
      )}
      {stage.name === 'flight' && (
        // The same component while seats are picked and held, so the seat map's stream stays open.
        <FlightView
          key={stage.flight.flight_id}
          flight={stage.flight}
          hold={stage.hold}
          onBack={() => setStage({ name: 'search' })}
          onHeld={(hold) => setStage({ ...stage, hold })}
          onHoldEnded={() => setStage({ ...stage, hold: null })}
          onBooked={(booking) => setStage({ name: 'booked', booking })}
        />
      )}
      {stage.name === 'booked' && (
        <>
          <BookingStatus key={stage.booking.booking_id} booking={stage.booking} />
          <button type="button" onClick={() => setStage({ name: 'search' })}>
            Book another flight
          </button>
        </>
      )}
    </section>
  )
}
