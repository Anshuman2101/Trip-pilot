# ADR-0007: Load testing with an open model, p99 and per-seat proof

**Status:** Accepted

## Context

The resume claim is "no double-booking under a flash-sale load, at p99 X ms". That needs a load test whose numbers mean something and whose correctness check can't be fooled. The office laptop has no Docker and CI machines are shared and noisy.

## Decision

- **k6 with `ramping-arrival-rate` (an open model):** buyers arrive at a fixed rate whether or not the server keeps up, as in a real flash sale. A closed model (fixed users looping) slows down with the server and hides latency (coordinated omission).
- **One buyer = one iteration:** look at the seat map, hold a random free seat, book it, then poll until the saga confirms it. All buyers target one flight, so 180 seats are fought over and the flight sells out.
- **Report p95 and p99 per step** (seat map, hold, book, booked-to-confirmed), not the average.
- **The correctness proof is part of the pass/fail:**
  - one threshold per seat (`seats_sold{seat:14A} count<=1`): no seat appears in two successful booking responses;
  - after the run, the seats booked in the database must equal the seats sold in responses (checked in the summary, and in CI).
- A `409` (someone else got the seat) is an expected answer, not an error. Unexpected errors must stay under 1%.
- **Where numbers come from:** CI runs the script at 20 buyers/s against local mode on every push, to check the script and the proof. Resume numbers come from full mode on a dedicated machine ([guide 04](../guides/04-load-test.md)), with the hardware written next to them.
- **Traffic simulator** (`simulator/`): bots that search, hold, abandon and book through the public API, so the system is busy and seats change while someone browses. It is a demo and soak tool, not a benchmark.

## Consequences

- A regression that sells a seat twice fails CI, not just a dashboard.
- Local-mode numbers are limited by SQLite (one writer at a time) and are not comparable with full mode. The CI run therefore keeps its correctness checks strict and its latency limits loose.
- **Found by this test:** at only 20 buyers/s in local mode, 121 of 180 bookings were not confirmed within 10 s and saga p95 was 51 s, because every SQLite transaction, even a read, took the single write lock, and status polling every 100 ms starved the saga. Fix: WAL mode plus read-only transactions without the write lock (seat map p99 2.4 s to 0.34 s, status checks 2.2 s to 0.29 s), and the script polls like a browser (every 0.5 s). After the fix all 180 bookings confirmed (book p99 3.2 s, saga p99 10.9 s); the remaining saga latency is SQLite's single writer, which full mode (PostgreSQL) doesn't have.
- The saga is asynchronous: under load, "booked" returns fast while confirmation lags. Measuring booked-to-confirmed separately makes that visible instead of hiding it.

## Alternatives considered

- **Closed model (`constant-vus`):** simpler, but measures how fast the users can go, not how the server copes with a burst.
- **Average latency:** hides the slow tail. A page with 10 calls at p99 gives about 1 in 10 page loads a slow call.
- **Locust / JMeter:** fine tools; k6 scripts are plain JavaScript, run headless in CI, and thresholds give a pass/fail exit code.
