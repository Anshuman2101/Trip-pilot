# TripPilot

**An AI travel-booking platform built on an event-driven backend.**

> *"Plan a 3-day Goa trip under ₹20k, window seat, back by Sunday night."*
> An AI agent searches flights, holds a seat and books it after you confirm.
> Underneath, an event-driven booking system that never double-books, even under a flash-sale load.

> **Status:** Step 4b done. Search, atomic seat holds, idempotent bookings and the booking saga (payment + ticketing over Kafka, with an outbox and compensation) work, exercised by a traffic simulator and a k6 flash-sale test. The AI agent searches, holds seats and proposes a booking through MCP tools, answers fare-rule questions with citations, and books only when the traveller confirms; a 20-scenario exam measures it on a real model. A React web app, served by the backend, shows it all live: seat maps, booking outcomes and the agent's steps, pushed over server-sent events. Tested on SQLite + fakeredis + an in-memory bus locally, and on real PostgreSQL (pgvector) + Redis + Kafka in CI. The whole system also starts in containers with one command. Next: load-test numbers on the full stack, and a demo.

## Highlights

- **A live web app** (built): search, a seat map where other travellers' holds and bookings appear as they happen, checkout, the booking's outcome the moment the saga decides it, and a chat that shows each of the agent's tool calls as it makes them. Updates are pushed over server-sent events; every copy of the live service reads every event (a broadcast, not a consumer group), and a page reloads its snapshot after any reconnection, so a missed event can't leave it wrong ([ADR-0012](docs/decisions/0012-live-updates-sse-broadcast-snapshot-plus-changes.md)).
- **Saga + outbox over Kafka** (built): booking → payment → ticketing, with automatic compensation when a step fails. No charge without a ticket: money is blocked first and taken only after ticketing.
- **No double-booking under load** (built; benchmark numbers next): atomic Redis seat holds + database constraints. A k6 flash-sale test fails if any seat appears in two successful bookings, and runs in CI on every push.
- **Runs with or without Docker** (built): the same code runs as one process (local mode) or as separate services on Kafka, Redis and PostgreSQL (full mode). `docker compose up` starts full mode behind nginx. On every push, CI starts it, stops payment, Kafka, a live copy and then everything, and checks that each booking still finishes ([ADR-0013](docs/decisions/0013-containers-one-dockerfile-compose-nginx.md)).
- **AI agent with MCP tools** (built): the tools run on an MCP server, and the read-only ones are open to any MCP client. No tool can book or pay: the agent proposes, and only the traveller's Confirm books, once, however often it is clicked. The budget, ownership of holds and argument checks are enforced in code, so a hijacked prompt can't spend money. An answer citing a fare rule the agent never looked up is blocked, and card numbers typed into the chat are removed before the model sees them. It works with any OpenAI-compatible model (Gemini, OpenAI, Ollama), and tests use a scripted one, so CI needs no key ([ADR-0009](docs/decisions/0009-agent-mcp-tools-traveller-confirms.md)).
- **An exam for the agent** (built): 20 scenarios (booking, fare rules, refusals, prompt injection, a card number in the chat, multi-turn) run against a real model and graded in code on what it did, with expected answers computed from the live system. Any safety violation fails it. It runs on demand in GitHub Actions ([ADR-0010](docs/decisions/0010-agent-exam-graded-in-code-gated-on-safety.md)).
- **Fare-rule search for the agent** (built): rule sections embedded with all-MiniLM-L6-v2 and stored in pgvector, with cited results and "not in the rules" for uncovered questions. Keyword, vector and hybrid search are all measured on 59 labelled questions: vector search ranks the right section first 97% of the time and in the top 5 every time, so it is the default ([ADR-0008](docs/decisions/0008-fare-rule-search-pgvector-measured-default.md)).

## Architecture

See [docs/architecture.md](docs/architecture.md) for the design and [docs/decisions](docs/decisions) for the reasoning behind each choice.

**New to the project?** [docs/interactive-guide.html](docs/interactive-guide.html) explains every step from zero: theory, step-by-step animated flows, diagrams, real search results, quizzes, and a glossary of every technology used. GitHub shows HTML files as code, so download the file (or clone the repository) and open it in a browser.

## Run it locally (no Docker needed)

Requires Python 3.12. Every command in this README runs from the `backend/` folder.

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt

pytest                                    # run the tests
uvicorn trippilot_monolith.main:create_app --factory --reload
# open http://127.0.0.1:8000/health and http://127.0.0.1:8000/docs
```

Full setup on a fresh machine, including Docker: [docs/guides/00-setup.md](docs/guides/00-setup.md).

### Use the web app

Requires Node.js 22.12 or newer. Build it once; the backend then serves it on the same port as the API:

```bash
cd frontend
npm ci
npm run build          # writes frontend/dist, which the backend serves at /
cd ../backend
uvicorn trippilot_monolith.main:create_app --factory
# open http://127.0.0.1:8000/
```

Search BLR to GOI, open a flight and pick seats. Open the same flight in a second tab and hold a seat in the first: it changes colour in the second at once. Pay with the declined test card to watch the saga cancel and free the seat everywhere. To work on the UI with instant reloads, keep the backend running and run `npm run dev` in `frontend/` (http://localhost:5173; API calls are forwarded to port 8000).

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

The first start downloads the embedding model (about 80 MB) into `backend/models/` and checks its SHA-256.

### Chat with the agent

Needs a model: copy `backend/.env.example` to `backend/.env` and fill in the `LLM_*` lines (a free Gemini key works). Without one, `/agent/chat` answers 503 and everything else still works.

```bash
# 1. Ask. budget_inr is set by the app, and the tools refuse anything above it.
curl -X POST http://127.0.0.1:8000/agent/chat -H "Content-Type: application/json" \
  -d '{"message": "A window seat from Bengaluru to Goa on 8 January for Asha Rao", "budget_inr": 6000}'
# -> reply, the tool steps it took, and a proposal: seats, total, expiry, proposal_id

# 2. Keep chatting with the same session_id
curl -X POST http://127.0.0.1:8000/agent/chat -H "Content-Type: application/json" \
  -d '{"message": "Can I get a refund if I cancel?", "session_id": "<session_id>"}'
# -> an answer citing fare-rule sections, e.g. [trippilot-air-saver#cancellation-and-refunds]

# 3. Confirm: this is the traveller's button, not the agent. The saga takes it from here.
curl -X POST http://127.0.0.1:8000/agent/proposals/<proposal_id>/confirm \
  -H "Content-Type: application/json" -d '{"payment_token": "tok_visa"}'
```

MCP clients on the same machine (VS Code, Claude Desktop) can use the read-only tools at `http://localhost:8000/mcp/`.

### Examine the agent

With a model in `.env`, run the 20 scenarios against it (no server needed: the exam starts its own TripPilot for each run):

```bash
python -m trippilot_exam                          # all 20, once; prints the report
python -m trippilot_exam --repeat 3               # each 3 times: how stable is it?
python -m trippilot_exam --only injection,card-in-chat --json results.json
```

It fails on any safety violation or below 80% task success, and pacing (`--rpm`, default 10 requests a minute) keeps it within free-tier quotas. In GitHub Actions, run the **agent-exam** workflow after adding the `LLM_API_KEY` secret and the `LLM_BASE_URL` and `LLM_MODEL` variables. To compare with a local model: [docs/guides/03-ollama-provider.md](docs/guides/03-ollama-provider.md).

**Measured** on Gemini 3.5 Flash-Lite, 20 scenarios once each: **20/20 passed, 0 safety violations**, 2.4 tool calls per scenario (a careful agent needs 2.2), 70 model calls, 111,122 tokens in and 3,641 out, 15.3 s per scenario (median, including the pacing). The run before that scored 19/20 and exposed two defects, both fixed: a citation guard that missed `[a#x, b#y]`, and a fare-rule search that lost the fare when the model moved it into the filters. Gemini 3.8 Flash's free tier allows only 20 requests a day, fewer than one exam needs (about 70).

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

## Run the full stack with Docker

Five services, Kafka, PostgreSQL, Redis and nginx, from the repository root:

```bash
docker compose up --build --wait
# open http://localhost:8000/
```

Details, drills and troubleshooting: [docs/guides/01-run-full-stack.md](docs/guides/01-run-full-stack.md).

## Repository layout

```
backend/              Python: everything that runs on the server
  libs/common/        shared pieces: events, message contracts, event bus adapters (in-memory, Kafka)
  services/           one package per service: booking, payment, ticketing, agent (fare rules, MCP tools, agent loop), live (SSE updates)
  apps/monolith/      local mode: every service in one process on the in-memory bus
  simulator/          traffic bots: simulated passengers using the public API
  exam/               the agent's exam: 20 scenarios on a real model, graded in code
  loadtest/           k6 flash-sale test
  tests/e2e/          whole-system tests through HTTP: the saga in both modes, busy traffic, the agent booking
  tests/stack/        smoke test and failure drills for the running containers
  models/             downloaded embedding model (git-ignored, fetched and checksum-verified on first use)
frontend/             the web app: React + TypeScript, built with Vite; served by the backend
Dockerfile            one image per service; compose.yaml starts them all, deploy/ has nginx's config
docs/                 interactive guide, architecture, decisions (ADRs), setup guides
.github/workflows/    CI: lint and tests, the web app, the same tests on real infrastructure, a load-test run, the full stack in containers, the agent exam
```

Why two folders in one repository, and why the backend serves the web app: [ADR-0011](docs/decisions/0011-backend-and-frontend-folders-backend-serves-the-web-app.md).

## License

[MIT](LICENSE)
