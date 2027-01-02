import type { Seat, SeatMap, SeatStatus } from '../api'
import { feedReducer } from './live'

/** What `/live/flights/{id}` sends as `event: seats`. */
export interface SeatChange {
  seats: string[]
  status: SeatStatus
  expires_at: string | null
}

export const MAX_SEATS = 9

export function applySeatChange(seats: Seat[], change: SeatChange): Seat[] {
  const changed = new Set(change.seats)
  return seats.map(
    (seat): Seat =>
      changed.has(seat.seat_no)
        ? { ...seat, status: change.status, held_until: change.status === 'held' ? change.expires_at : null }
        : seat,
  )
}

/** A hold ends silently in Redis (its keys expire, no event), so past its end a seat shows free. */
export function freeExpiredHolds(seats: Seat[], now: number): Seat[] {
  return seats.map(
    (seat): Seat =>
      seat.status === 'held' && seat.held_until !== null && Date.parse(seat.held_until) <= now
        ? { ...seat, status: 'free', held_until: null }
        : seat,
  )
}

/** The cabin row by row, each row's seats in A-F order. */
export function cabinRows(seats: Seat[]): { row: number; seats: Seat[] }[] {
  const rows = new Map<number, Seat[]>()
  for (const seat of seats) {
    const row = Number.parseInt(seat.seat_no, 10)
    rows.set(row, [...(rows.get(row) ?? []), seat])
  }
  return [...rows]
    .sort(([a], [b]) => a - b)
    .map(([row, rowSeats]) => ({ row, seats: rowSeats.sort((a, b) => a.seat_no.localeCompare(b.seat_no)) }))
}

export const seatMapFeed = feedReducer<SeatMap, SeatChange>((map, change) => ({
  ...map,
  seats: applySeatChange(map.seats, change),
}))
