# ADR-0003: Seat holds in Redis, PostgreSQL as the final guard

**Status:** Accepted

## Context

Many users can try to reserve the same seat at the same moment (flash sales, the traffic simulator, the AI agent). A seat must be reserved for a few minutes while the user pays, and most of those reservations are abandoned. Two users must never end up with the same seat.

## Decision

- A **hold** is a set of Redis keys `seat:{flight}:{seat}` with a 10-minute TTL. One Lua script checks that every requested seat is free and holds them all, or holds none. Redis runs a script without interleaving other commands, so of two users racing for a seat, exactly one wins.
- Only the hold that owns a seat can release it: the release script deletes a seat key only if it still contains that hold's id. After a TTL expiry the seat may belong to someone else.
- A **booking** turns a hold into rows in PostgreSQL. Every sold seat is a row in `booked_seats` with primary key `(flight_id, seat_no)`, written in the same transaction as the booking. This constraint, not Redis, is what makes double-booking impossible.
- Before holding, the service reads PostgreSQL for seats that are already sold. Search results ignore holds: search is a hint, the hold is the real check.
- Local mode runs the same Lua scripts on fakeredis (in-process). SQLite runs in WAL mode; transactions that write start with `BEGIN IMMEDIATE`, otherwise concurrent read-then-write transactions fail with `database is locked` and lose updates. Read-only transactions start with a plain `BEGIN`, so reads never queue for the write lock (a load test showed status polling starving the saga when they did).

## Consequences

- No row locks are held while a user pays; abandoned holds disappear by themselves, with no clean-up job.
- If Redis loses its data (restart, failover), users in the middle of paying can lose their hold, and two users can briefly hold the same seat. The primary key still lets only one of them book it (tested by `test_database_blocks_double_booking_when_redis_forgets_a_hold`).
- Hold keys of one hold live on different Redis Cluster slots. Moving to Redis Cluster would need hash tags (`seat:{flight}:...`) and a hold id that includes the flight.

## Alternatives considered

- **`SELECT ... FOR UPDATE` held until payment finishes**: blocks every other user of that row for minutes, ties up database connections, and needs a clean-up job for abandoned checkouts.
- **A `holds` table with `expires_at` in PostgreSQL**: correct and simpler at small scale, but every hold, expiry and seat-map read hits the main database under the heaviest traffic.
- **Redis `GET` then `SET`**: two separate commands; another user can take the seat between them.
