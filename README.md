# TripPilot

**An AI travel-booking platform built on an event-driven backend.**

> *"Plan a 3-day Goa trip under ₹20k, window seat, back by Sunday night."*
> An AI agent searches flights, holds a seat and books it after you confirm.
> Underneath, an event-driven booking system that never double-books, even under a flash-sale load.

> **Status:** Step 3 of 4, first half. Search, atomic seat holds, idempotent bookings and the booking saga (payment + ticketing over Kafka, with an outbox and compensation) work, exercised by a traffic simulator and a k6 flash-sale test. Fare-rule search for the AI agent works and is measured on labelled questions. Tested on SQLite + fakeredis + an in-memory bus locally, and on real PostgreSQL (pgvector) + Redis + Kafka in CI. The agent itself (MCP tools, guardrails) comes next.

## Highlights

- **Saga + outbox over Kafka** (built): booking → payment → ticketing, with automatic compensation when a step fails. No charge without a ticket: money is blocked first and taken only after ticketing.
- **No double-booking under load** (built; benchmark numbers next): atomic Redis seat holds + database constraints. A k6 flash-sale test fails if any seat appears in two successful bookings, and runs in CI on every push.
- **Runs with or without Docker** (built): the same code runs as one process (local mode) or as separate services on Kafka, Redis and PostgreSQL (full mode).
- **AI agent with MCP tools** (planned): searches and books flights, requires human approval before payment, measured by an evaluation suite.
- **Fare-rule search for the agent** (built): rule sections embedded with all-MiniLM-L6-v2 and stored in pgvector, with cited results and "not in the rules" for uncovered questions. Keyword, vector and hybrid search are all measured on 59 labelled questions: vector search ranks the right section first 97% of the time and in the top 5 every time, so it is the default ([ADR-0008](docs/decisions/0008-fare-rule-search-pgvector-measured-default.md)).

## Architecture

See [docs/architecture.md](docs/architecture.md) for the design and [docs/decisions](docs/decisions) for the reasoning behind each choice.

**New to the project?** [docs/interactive-guide.html](docs/interactive-guide.html) explains every step from zero: theory, step-by-step animated flows, diagrams, real search results, quizzes, and a glossary of every technology used. GitHub shows HTML files as code, so download the file (or clone the repository) and open it in a browser.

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

### Ask the fare rules

```bash
curl "http://127.0.0.1:8000/fare-rules/search?q=Can+I+get+my+money+back+on+a+Monsoon+Air+Saver+ticket"
curl "http://127.0.0.1:8000/fare-rules/search?q=Do+I+need+a+visa+for+Thailand"  # "found": false
python -m trippilot_agent.evals.retrieval                                  # keyword vs vector vs hybrid
```

The first start downloads the embedding model (about 80 MB) into `models/` and checks its SHA-256.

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
models/          downloaded embedding model (git-ignored, fetched and checksum-verified on first use)
docs/            interactive guide, architecture, decisions (ADRs), setup guides
```

## License

[MIT](LICENSE)
