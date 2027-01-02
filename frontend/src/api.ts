// The backend's HTTP API as the web app uses it. Paths are relative: pages and API share one origin.
import { SseParser } from './lib/sse'

export type SeatStatus = 'free' | 'held' | 'booked'
export type SeatType = 'window' | 'middle' | 'aisle'
export type BookingStatus = 'PENDING' | 'PAYMENT_AUTHORIZED' | 'TICKETED' | 'CONFIRMED' | 'CANCELLED'

export interface Flight {
  flight_id: string
  flight_no: string
  airline: string
  origin: string
  destination: string
  departs_at: string
  arrives_at: string
  aircraft: string
  fare_inr: number
  seats_left: number
}

export interface Seat {
  seat_no: string
  type: SeatType
  status: SeatStatus
  held_until: string | null
}

export interface SeatMap {
  flight_id: string
  seats: Seat[]
}

export interface Hold {
  hold_id: string
  flight_id: string
  seats: string[]
  expires_at: string
}

export interface Booking {
  booking_id: string
  flight_id: string
  status: BookingStatus
  passenger_name: string
  seats: string[]
  total_inr: number
  ticket_no: string | null
  cancel_reason: string | null
  created_at: string
}

export interface ChatStep {
  tool: string
  arguments: Record<string, unknown>
  ok: boolean
  result: string
}

export interface Proposal {
  proposal_id: string
  flight_id: string
  seats: string[]
  passenger_name: string
  total_inr: number
  expires_at: string
}

export interface ChatReply {
  session_id: string
  reply: string
  proposals: Proposal[]
  citations: { id: string; citation: string }[]
  steps: ChatStep[]
  usage: { model_calls: number; tool_calls: number; input_tokens: number; output_tokens: number }
  stopped: string | null
}

export interface ChatRequest {
  message: string
  session_id: string | null
  budget_inr: number | null
}

export type ChatEvent =
  | { event: 'session'; session_id: string }
  | { event: 'step'; step: ChatStep }
  | { event: 'reply'; reply: ChatReply }
  | { event: 'error'; status: number; detail: string }

// Test card tokens of the mock payment provider.
export const CARDS = [
  { token: 'tok_visa', label: 'Visa test card (approved)' },
  { token: 'tok_chargeDeclined', label: 'Test card that is declined' },
]

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof TypeError) return 'Cannot reach TripPilot. Check that the server is running.'
  return error instanceof Error ? error.message : String(error)
}

async function detail(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown }
    if (typeof body.detail === 'string') return body.detail
    if (Array.isArray(body.detail)) return body.detail.map((item: { msg?: string }) => item.msg).join('; ')
  } catch {
    // Not JSON: the status line below is all there is.
  }
  return `${response.status} ${response.statusText}`.trim()
}

async function call<T>(method: string, path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? headers : { 'Content-Type': 'application/json', ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) throw new ApiError(response.status, await detail(response))
  return (response.status === 204 ? undefined : await response.json()) as T
}

export const getJson = <T>(path: string) => call<T>('GET', path)

const id = encodeURIComponent

export const paths = {
  seatMap: (flightId: string) => `/flights/${id(flightId)}/seats`,
  flightUpdates: (flightId: string) => `/live/flights/${id(flightId)}`,
  booking: (bookingId: string) => `/bookings/${id(bookingId)}`,
  bookingUpdates: (bookingId: string) => `/live/bookings/${id(bookingId)}`,
}

export const api = {
  searchFlights: (origin: string, destination: string, date: string) =>
    call<Flight[]>('GET', `/flights?${new URLSearchParams({ origin, destination, date })}`),
  hold: (flightId: string, seats: string[], idempotencyKey: string) =>
    call<Hold>('POST', '/holds', { flight_id: flightId, seats }, { 'Idempotency-Key': idempotencyKey }),
  release: (holdId: string) => call<void>('DELETE', `/holds/${id(holdId)}`),
  book: (holdId: string, passengerName: string, paymentToken: string, idempotencyKey: string) =>
    call<Booking>(
      'POST',
      '/bookings',
      { hold_id: holdId, passenger_name: passengerName, payment_token: paymentToken },
      { 'Idempotency-Key': idempotencyKey },
    ),
  confirmProposal: (proposalId: string, paymentToken: string) =>
    call<Booking>('POST', `/agent/proposals/${id(proposalId)}/confirm`, { payment_token: paymentToken }),
}

/** One Idempotency-Key per action (Step 1). getRandomValues also works on plain http, unlike randomUUID. */
export function newIdempotencyKey(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('')
}

/** The agent chat as server-sent events. EventSource can only GET, so this reads a POST response. */
export async function streamChat(
  request: ChatRequest,
  onEvent: (event: ChatEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch('/agent/chat/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(request),
    signal,
  })
  if (!response.ok || response.body === null) throw new ApiError(response.status, await detail(response))
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  const parser = new SseParser()
  for (;;) {
    const { done, value } = await reader.read()
    if (done) return
    for (const { event, data } of parser.feed(value)) {
      const body = JSON.parse(data)
      if (event === 'session') onEvent({ event, session_id: body.session_id })
      else if (event === 'step') onEvent({ event, step: body })
      else if (event === 'reply') onEvent({ event, reply: body })
      else if (event === 'error') onEvent({ event, status: body.status, detail: body.detail })
    }
  }
}
