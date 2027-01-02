import type { Seat } from '../api'
import { countdown } from '../lib/format'
import { cabinRows } from '../lib/seats'

interface Props {
  seats: Seat[]
  selected: string[]
  mine: string[] // in this traveller's hold
  now: number
  onToggle?: (seatNo: string) => void // absent: seats can't be picked (during checkout)
}

export function SeatMap({ seats, selected, mine, now, onToggle }: Props) {
  return (
    <div className="cabin" role="group" aria-label="Seat map">
      <div className="cabin-row cabin-head" aria-hidden="true">
        <span>A</span>
        <span>B</span>
        <span>C</span>
        <span />
        <span>D</span>
        <span>E</span>
        <span>F</span>
      </div>
      {cabinRows(seats).map(({ row, seats: rowSeats }) => {
        const button = (seat: Seat) => (
          <SeatButton
            key={seat.seat_no}
            seat={seat}
            selected={selected.includes(seat.seat_no)}
            mine={mine.includes(seat.seat_no)}
            now={now}
            onToggle={onToggle}
          />
        )
        return (
          <div className="cabin-row" key={row}>
            {rowSeats.slice(0, 3).map(button)}
            <span className="row-no" aria-hidden="true">
              {row}
            </span>
            {rowSeats.slice(3).map(button)}
          </div>
        )
      })}
    </div>
  )
}

interface SeatProps {
  seat: Seat
  selected: boolean
  mine: boolean
  now: number
  onToggle?: (seatNo: string) => void
}

function SeatButton({ seat, selected, mine, now, onToggle }: SeatProps) {
  const look = mine ? 'mine' : selected ? 'selected' : seat.status
  const heldFor = seat.status === 'held' && seat.held_until ? ` for ${countdown(Date.parse(seat.held_until) - now)}` : ''
  const state = { mine: 'held by you', selected: 'selected', free: 'free', booked: 'booked', held: `held${heldFor}` }[look]
  const label = `${seat.seat_no}, ${seat.type} seat, ${state}`
  return (
    <button
      type="button"
      className={`seat ${look}`}
      title={label}
      aria-label={label}
      aria-pressed={onToggle ? selected : undefined}
      disabled={!onToggle || (seat.status !== 'free' && !selected)}
      onClick={() => onToggle?.(seat.seat_no)}
    />
  )
}
