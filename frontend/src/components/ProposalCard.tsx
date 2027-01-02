import { useState } from 'react'
import { api, CARDS, errorText, type Booking, type Proposal } from '../api'
import { useNow } from '../hooks/useNow'
import { countdown, formatInr } from '../lib/format'
import { BookingStatus } from './BookingStatus'

/** The assistant proposes; only this button books. The proposal id is the booking's Idempotency-Key. */
export function ProposalCard({ proposal }: { proposal: Proposal }) {
  const now = useNow()
  const [card, setCard] = useState(CARDS[0].token)
  const [booking, setBooking] = useState<Booking | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const left = Date.parse(proposal.expires_at) - now

  async function confirm() {
    setBusy(true)
    setError(null)
    try {
      setBooking(await api.confirmProposal(proposal.proposal_id, card))
    } catch (e) {
      setError(errorText(e))
    } finally {
      setBusy(false)
    }
  }

  if (booking) return <BookingStatus booking={booking} />
  return (
    <div className="proposal">
      <div className="hold-line">
        <span>
          <b>{proposal.flight_id}</b> · seats {proposal.seats.join(', ')} · {proposal.passenger_name}
        </span>
        <span className="fare">{formatInr(proposal.total_inr)}</span>
      </div>
      <div className="actions">
        <span className="muted">{left > 0 ? `Seats held for ${countdown(left)}` : 'The hold ended'}</span>
        <select aria-label="Card" value={card} onChange={(e) => setCard(e.target.value)}>
          {CARDS.map(({ token, label }) => (
            <option key={token} value={token}>
              {label}
            </option>
          ))}
        </select>
        <button type="button" className="primary" disabled={busy || left <= 0} onClick={confirm}>
          {busy ? 'Booking…' : 'Confirm and pay'}
        </button>
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}
