# ADR-0004: Idempotency keys for holds and bookings

**Status:** Accepted

## Context

Clients retry when a request times out: a browser on a bad network, a user double-clicking, or the AI agent repeating a tool call. A retried `POST /bookings` must not create a second booking, and a retried `POST /holds` must not take more seats.

## Decision

- `POST /holds` and `POST /bookings` require an `Idempotency-Key` header. The client creates one key per action and sends the same key on every retry of it.
- The server stores the key with a SHA-256 hash of the request body:
  - same key, same body → the original response again, with `Idempotent-Replayed: true`;
  - same key, different body → `422`, because the key was reused for a different request.
- **Each key is stored next to the state it protects**, so both survive or vanish together:
  - **Bookings:** in PostgreSQL (`idempotency_keys`), in the same transaction as the booking. A retry finds both or neither.
  - **Holds:** in Redis, set by the same Lua script as the hold and with the same TTL.
- Concurrent retries of one booking race to insert the same rows. The loser gets a unique-constraint error, finds the key saved by the winner and returns the winner's booking.

## Consequences

- Retries are safe without the client knowing whether the first attempt succeeded.
- A hold retried after it was released returns `409`, not a new hold. After a hold expires its key expires too, so a late retry simply makes a new hold.
- Keys are global for now. Once requests carry a user identity (JWT), keys should be scoped per user.
- Booking keys are kept forever for now; a job deleting keys older than 24 hours comes with the background workers in Step 2.

## Alternatives considered

- **Rely on the unique seat constraint only**: blocks the second booking, but the retry gets an error instead of the booking it already made.
- **Keys in Redis only**: fast, but a Redis restart would forget them while the bookings remain, and a retry could then book again.
- **Treat a reused key with a different body as a new request**: hides client bugs, and the key then points to two requests, so a later retry of either can get the other one's result.
