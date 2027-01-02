import { useState, type FormEvent } from 'react'
import { api, errorText, type Flight } from '../api'
import { localDate } from '../lib/format'

const AIRPORTS = [
  ['BLR', 'Bengaluru'],
  ['BOM', 'Mumbai'],
  ['CCU', 'Kolkata'],
  ['COK', 'Kochi'],
  ['DEL', 'Delhi'],
  ['GOI', 'Goa'],
  ['HYD', 'Hyderabad'],
  ['MAA', 'Chennai'],
] as const

const SCHEDULE_DAYS = 14 // the simulated airline publishes two weeks of flights

export function SearchForm({ onResults }: { onResults: (flights: Flight[]) => void }) {
  const [today] = useState(() => new Date())
  const [origin, setOrigin] = useState('BLR')
  const [destination, setDestination] = useState('GOI')
  const [date, setDate] = useState(() => localDate(today, 1))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function search(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      onResults(await api.searchFlights(origin, destination, date))
    } catch (e) {
      setError(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  const airportOptions = AIRPORTS.map(([code, city]) => (
    <option key={code} value={code}>
      {city} ({code})
    </option>
  ))

  return (
    <form className="search" onSubmit={search}>
      <label>
        From
        <select value={origin} onChange={(e) => setOrigin(e.target.value)}>
          {airportOptions}
        </select>
      </label>
      <button
        type="button"
        className="swap"
        aria-label="Swap origin and destination"
        onClick={() => {
          setOrigin(destination)
          setDestination(origin)
        }}
      >
        ⇄
      </button>
      <label>
        To
        <select value={destination} onChange={(e) => setDestination(e.target.value)}>
          {airportOptions}
        </select>
      </label>
      <label>
        Date
        <input
          type="date"
          value={date}
          min={localDate(today)}
          max={localDate(today, SCHEDULE_DAYS - 1)}
          required
          onChange={(e) => setDate(e.target.value)}
        />
      </label>
      <button type="submit" className="primary" disabled={busy || origin === destination}>
        {busy ? 'Searching…' : 'Search'}
      </button>
      {origin === destination && <p className="hint">Pick two different airports.</p>}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </form>
  )
}
