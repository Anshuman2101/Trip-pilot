# ADR-0005: Orchestrated booking saga with a transactional outbox

**Status:** Accepted

## Context

A booking spans three services, each with its own database: booking (seats), payment (money) and ticketing (the airline ticket). One database transaction can't cover all three. A customer must never be charged without a ticket, and a failed booking must give back its seats and money.

## Decision

- **Orchestration:** the booking service runs the saga as a state machine on the booking row and sends each step a command:

  `PENDING → PAYMENT_AUTHORIZED → TICKETED → CONFIRMED`, or `CANCELLED` when a step fails.

  | Reply | Expected status | Next status | Next command(s) |
  |---|---|---|---|
  | PaymentAuthorized | PENDING | PAYMENT_AUTHORIZED | IssueTicket |
  | TicketIssued | PAYMENT_AUTHORIZED | TICKETED | CapturePayment |
  | PaymentCaptured | TICKETED | CONFIRMED | BookingConfirmed (event) |
  | PaymentDeclined | PENDING | CANCELLED | BookingCancelled; seats released |
  | TicketFailed | PAYMENT_AUTHORIZED | CANCELLED | VoidPayment, BookingCancelled; seats released |

- **Authorize, then capture:** payment first only blocks the money. It's captured after the ticket is issued, so a ticketing failure voids the authorization instead of refunding a charge.
- **Transactional outbox:** a state change and the commands it causes are saved in **one transaction** (the `outbox` table). A relay publishes unpublished rows in order and then marks them, waking up right after each commit and polling every second as a safety net.
- **Idempotent steps:** every transition is a compare-and-set (`UPDATE ... WHERE status = expected`). A duplicate or out-of-order reply matches no row and changes nothing.
- **Payment and ticketing have no outbox:** they react to commands. Each saves its outcome keyed by `booking_id` before replying. If it dies before replying, the command is delivered again (its offset was never committed) and the saved outcome is sent again.
- Choreography is kept for side effects: `BookingConfirmed`/`BookingCancelled` go to `booking.events` for anyone interested (notifications, live updates).

## Consequences

- One place shows where every booking is and why it ended. The saga is easy to test by faking replies.
- Messages can be published more than once (relay crash between publish and mark), so every consumer must be idempotent.
- Between steps the booking is visibly in progress (`PENDING`, `PAYMENT_AUTHORIZED`, `TICKETED`). Clients poll the booking, and later get live updates.
- **Not handled yet:** a step that never answers (service down for hours). It needs saga timeouts: cancel and void bookings stuck in `PENDING`/`PAYMENT_AUTHORIZED`, retry capture for `TICKETED`.
- The relay polls the database. LISTEN/NOTIFY or change data capture (Debezium) would avoid polling at high volume.

## Alternatives considered

- **Two-phase commit:** locks data in every service until all agree, stalls if the coordinator dies, and Kafka and payment providers don't support it.
- **Choreography for the main flow:** no central owner; with more steps it gets hard to answer "where is booking X stuck?".
- **Publish to Kafka inside the request after committing:** a crash between the commit and the publish loses the message (the dual-write problem).
- **Kafka transactions:** they make Kafka writes atomic with Kafka offsets, not with a PostgreSQL commit.
- **Capture first, refund on failure:** customers see a charge and a refund, and refunds cost money and can fail.
