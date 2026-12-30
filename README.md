# TripPilot

**An AI travel-booking platform built on an event-driven backend.**

> *"Plan a 3-day Goa trip under ₹20k, window seat, back by Sunday night."*
> An AI agent searches flights, holds a seat and books it after you confirm.
> Underneath, an event-driven booking system that never double-books, even under a flash-sale load.

> **Status:** Step 2 of 4. Search, atomic seat holds, idempotent bookings and the booking saga (payment + ticketing over Kafka, with an outbox and compensation) work. A traffic simulator and a k6 flash-sale test exercise them under contention. Tested on SQLite + fakeredis + an in-memory bus locally, and on real PostgreSQL + Redis + Kafka in CI. The AI agent comes next.

## Highlights

- **Saga + outbox over Kafka** (built): booking → payment → ticketing, with automatic compensation when a step fails. No charge without a ticket: money is blocked first and taken only after ticketing.
- **No double-booking under load** (built; benchmark numbers next): atomic Redis seat holds + database constraints. A k6 flash-sale test fails if any seat appears in two successful bookings, and runs in CI on every push.
- **Runs with or without Docker** (built): the same code runs as one process (local mode) or as separate services on Kafka, Redis and PostgreSQL (full mode).
- **AI agent with MCP tools** (planned): searches and books flights, requires human approval before payment, measured by an evaluation suite.
- **Hybrid search over fare rules** (planned): pgvector (meaning) + Postgres full-text search (keywords), with cited answers.

## Architecture

See [docs/architecture.md](docs/architecture.md) for the design and [docs/decisions](docs/decisions) for the reasoning behind each choice.

## Run it locally (no Docker needed)

Requires Python 3.12.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt

pytest                                    # run the tests
uvicorn trippilot_monolith.main:create_app --factory --reload
# open http://127.0.0.1:8000/health and http://127.0.0.1:8000/docs
```

Full setup on a fresh machine, including Docker: [docs/guides/00-setup.md](docs/guides/00-setup.md).

### Try it

Open http://127.0.0.1:8000/docs, or use curl (replace the date with one in the next 14 days):

```bash
# 1. Search flights
curl "http://127.0.0.1:8000/flights?origin=BLR&destination=GOI&date=2027-01-08"

# 2. Hold two seats for 10 minutes (use a flight_id from step 1)
curl -X POST http://127.0.0.1:8000/holds -H "Content-Type: application/json" \
  -H "Idempotency-Key: hold-$(date +%s)" -d '{"flight_id": "TP105-20270108", "seats": ["14A", "14B"]}'

# 3. Book them (use the hold_id from step 2)
curl -X POST http://127.0.0.1:8000/bookings -H "Content-Type: application/json" \
  -H "Idempotency-Key: book-$(date +%s)" -d '{"hold_id": "<hold_id>", "passenger_name": "Asha Rao"}'

# 4. Watch the saga finish: PENDING -> CONFIRMED, with a ticket number
curl http://127.0.0.1:8000/bookings/<booking_id>
curl http://127.0.0.1:8000/payments/<booking_id>     # CAPTURED
```

- Send the same request twice with the same `Idempotency-Key`: you get the same booking back with `Idempotent-Replayed: true`, not a second booking.
- Book with `"payment_token": "tok_chargeDeclined"`: the booking ends `CANCELLED` and the seats are free again.
- Start with `TICKETING_FAILURE_RATE=1` to watch a ticketing failure void the payment: nobody is charged.

### Simulate traffic

With the app running, start simulated passengers who search, hold (and sometimes abandon) and book:

```bash
python -m trippilot_simulator --bots 20 --duration 60
python -m trippilot_simulator --route BLR-GOI --days 1    # everyone on one route: real contention
```

It prints progress every 5 s, then the booking outcomes and the number of double-booked seats (always 0).

### Load test

[k6](https://grafana.com/docs/k6/latest/set-up/install-k6/) flash sale: buyers arrive at a fixed rate and race for the 180 seats of one flight.

```bash
k6 run loadtest/flash-sale.js
```

It fails if a seat is sold twice or p99 latency exceeds the limit, and compares seats sold with the database. How to run it for real numbers: [docs/guides/04-load-test.md](docs/guides/04-load-test.md).

## Repository layout

```
libs/common/     shared pieces: events, message contracts, event bus adapters (in-memory, Kafka)
services/        one package per service: booking, payment, ticketing (agent next)
apps/monolith/   local mode: every service in one process on the in-memory bus
simulator/       traffic bots: simulated passengers using the public API
loadtest/        k6 flash-sale test
tests/e2e/       whole-system tests through HTTP: the saga in both modes, busy traffic
docs/            architecture, decisions (ADRs), setup guides
```

## License

[MIT](LICENSE)
