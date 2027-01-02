import { describe, expect, it } from 'vitest'
import type { Seat, SeatStatus } from '../api'
import { bookingFeed } from './bookings'
import { applySeatChange, cabinRows, freeExpiredHolds } from './seats'

const seat = (seat_no: string, status: SeatStatus = 'free', held_until: string | null = null): Seat => ({
  seat_no,
  type: 'window',
  status,
  held_until,
})

describe('seat changes', () => {
  it('changes only the named seats; a held seat learns when its hold ends', () => {
    const seats = applySeatChange([seat('1A'), seat('1B'), seat('1C')], {
      seats: ['1A', '1C'],
      status: 'held',
      expires_at: '2027-01-08T10:10:00Z',
    })
    expect(seats).toEqual([
      seat('1A', 'held', '2027-01-08T10:10:00Z'),
      seat('1B'),
      seat('1C', 'held', '2027-01-08T10:10:00Z'),
    ])
  })

  it('forgets the hold end once a seat is booked or free', () => {
    const held = [seat('1A', 'held', '2027-01-08T10:10:00Z')]
    expect(applySeatChange(held, { seats: ['1A'], status: 'booked', expires_at: null })).toEqual([seat('1A', 'booked')])
  })

  it('shows a hold as free once its end has passed, with no event from the server', () => {
    const seats = [seat('1A', 'held', '2027-01-08T10:10:00Z'), seat('1B', 'held', '2027-01-08T10:20:00Z')]
    expect(freeExpiredHolds(seats, Date.parse('2027-01-08T10:15:00Z'))).toEqual([
      seat('1A'),
      seat('1B', 'held', '2027-01-08T10:20:00Z'),
    ])
  })

  it('lays the cabin out row by row in number order, each row A to F', () => {
    const rows = cabinRows([seat('10B'), seat('2B'), seat('10A'), seat('2A')])
    expect(rows.map(({ row, seats }) => [row, seats.map((s) => s.seat_no)])).toEqual([
      [2, ['2A', '2B']],
      [10, ['10A', '10B']],
    ])
  })
})

describe('booking outcome', () => {
  it('merges the saga outcome into the booking', () => {
    const pending = {
      booking_id: 'b1',
      flight_id: 'TP105-20270108',
      status: 'PENDING' as const,
      passenger_name: 'Asha Rao',
      seats: ['14A'],
      total_inr: 4200,
      ticket_no: null,
      cancel_reason: null,
      created_at: '2027-01-02T10:00:00Z',
    }
    const feed = [
      { type: 'connected' as const },
      { type: 'snapshot' as const, state: pending },
      { type: 'change' as const, change: { status: 'CONFIRMED' as const, ticket_no: '0981234567890' } },
    ].reduce(bookingFeed, { state: null, waiting: true, early: [] })
    expect(feed.state).toEqual({ ...pending, status: 'CONFIRMED', ticket_no: '0981234567890' })
  })
})
