import { useRef, useState, type FormEvent } from 'react'
import { api, ApiError, CARDS, errorText, newIdempotencyKey, type Booking, type Flight, type Hold } from '../api'
import { countdown, formatInr } from '../lib/format'

interface Props {
  flight: Flight
  hold: Hold
  now: number
  onBooked: (booking: Booking) => void
  onEnded: () => void
}

export function Checkout({ flight, hold, now, onBooked, onEnded }: Props) {
  const [name, setName] = useState('')
  const [card, setCard] = useState(CARDS[0].token)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const bookingKey = useRef<string | null>(null)
  const total = formatInr(flight.fare_inr * hold.seats.length)
  const left = Date.parse(hold.expires_at) - now

  async function book(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    // Kept when no answer came back, so pressing Book again replays the same booking, never a second.
    const key = (bookingKey.current ??= newIdempotencyKey())
    try {
      onBooked(await api.book(hold.hold_id, name.trim(), card, key))
    } catch (e) {
      if (e instanceof ApiError && e.status < 500) bookingKey.current = null
      setError(errorText(e))
      setBusy(false)
    }
  }

  async function release() {
    setBusy(true)
    try {
      await api.release(hold.hold_id)
    } catch {
      // Nothing to do: an unreleased hold simply expires.
    }
    onEnded()
  }

  if (left <= 0) {
    return (
      <div className="checkout">
        <p>Your hold on {hold.seats.join(', ')} ended, and those seats are free again.</p>
        <div className="actions">
          <button type="button" className="primary" onClick={onEnded}>
            Pick seats again
          </button>
        </div>
      </div>
    )
  }

  return (
    <form className="checkout" onSubmit={book}>
      <div className="hold-line">
        <span>
          Holding <b>{hold.seats.join(', ')}</b> for <b className="timer">{countdown(left)}</b>
        </span>
        <span className="fare">{total}</span>
      </div>
      <label>
        Passenger name
        <input
          value={name}
          required
          maxLength={100}
          autoComplete="name"
          placeholder="As on the ID"
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      <label>
        Card
        <select value={card} onChange={(e) => setCard(e.target.value)}>
          {CARDS.map(({ token, label }) => (
            <option key={token} value={token}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <div className="actions">
        <button type="button" disabled={busy} onClick={release}>
          Release seats
        </button>
        <button type="submit" className="primary" disabled={busy || !name.trim()}>
          {busy ? 'Booking…' : `Book and pay ${total}`}
        </button>
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <p className="hint">A mock payment provider with test cards: nothing is really charged.</p>
    </form>
  )
}
