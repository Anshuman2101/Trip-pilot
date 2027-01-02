# Architecture

## Big picture: the whole system

Solid arrows are synchronous calls (HTTP, gRPC, MCP). Dotted arrows are asynchronous events through Kafka. Parts marked *Phase 2* or *Phase 3* are planned.

```mermaid
flowchart TB
  subgraph CL["Clients"]
    WEB["React web app<br/>search · seat map · AI chat"]
    MCPC["External MCP clients<br/>optional · read-only tools"]
    BOTS["Simulated passengers<br/>traffic bots"]
  end

  subgraph EDGE["Edge"]
    GW["API Gateway<br/>TLS · JWT auth · rate limits"]
    SSE["Live updates (SSE)<br/>seats · booking outcomes"]
  end

  subgraph CORE["Request services"]
    AG["AI Agent<br/>guardrails · proposals"]
    MCP["MCP tool server<br/>search · fare rules · hold · propose"]
    SR["Search & Pricing<br/>C++ gRPC in Phase 2"]
    BK["Booking service<br/>holds · idempotency · saga orchestrator · outbox"]
  end

  subgraph AI["AI"]
    LLM["LLM<br/>Gemini / OpenAI / Ollama"]
    EMB["Embedding model<br/>all-MiniLM-L6-v2"]
  end

  subgraph DATA["Data"]
    RD[("Redis<br/>seat holds · offers · rate limits · cache")]
    PG[("PostgreSQL<br/>bookings · outbox · idempotency keys<br/>fare rules + pgvector + full-text")]
  end

  K{{"Kafka<br/>booking · payment · ticket · inventory · flight.status · dead-letter"}}

  subgraph ASYNC["Event-driven services"]
    PAY["Payment - mock<br/>authorize · capture · refund"]
    TKT["Ticketing"]
    NOT["Notifications"]
    DIS["Disruption & rebooking<br/>Phase 2"]
    PRV["GDPR erasure<br/>Phase 2"]
  end

  subgraph SIMW["Simulated airline world"]
    SEED["Seed data<br/>airports · routes · schedules · seat maps"]
    INJ["Disruption & chaos injector"]
  end

  subgraph OPS["Platform"]
    CI["GitHub Actions CI<br/>lint · tests · real-infra tests"]
    OBS["OpenTelemetry · Prometheus · Grafana<br/>Phase 2"]
    K8S["Kubernetes · Helm · ArgoCD<br/>Azure via Terraform · Phase 3"]
  end

  WEB -->|REST| GW
  MCPC -->|MCP over OAuth| GW
  BOTS -->|REST| GW
  SSE -.->|live updates| WEB

  GW --> AG
  GW -->|external MCP| MCP
  GW --> SR
  GW --> BK
  GW -->|rate limits| RD

  AG -->|prompt + tools| LLM
  AG -->|tool calls| MCP
  AG -.->|agent steps, streamed| WEB
  MCP --> SR
  MCP --> BK
  MCP -->|fare-rule search| PG
  MCP -->|embed query| EMB

  SR --> RD
  SR --> PG
  BK -->|atomic seat hold| RD
  BK -->|booking + outbox| PG
  BK -.->|outbox relay| K

  K -.-> PAY
  K -.-> TKT
  K -.-> NOT
  K -.-> DIS
  K -.-> PRV
  K -.->|results| BK
  K -.->|inventory.events · booking.events| SSE
  PAY -.-> K
  TKT -.-> K

  SEED --> PG
  INJ -.->|flight.status| K
  CI -->|deploys| K8S
```

## Zoomed-in views

Two closer views of the same system. Every build step is explained from zero, with step-by-step flows, in [interactive-guide.html](interactive-guide.html) (open it in a browser).

### 1. Request path (synchronous)

```mermaid
flowchart LR
  WEB["React web app<br/>search · seat map · AI chat"]
  GW["API Gateway<br/>TLS · JWT · rate limits"]
  AG["AI Agent<br/>guardrails · proposals"]
  LLM["LLM<br/>Gemini / OpenAI / Ollama"]
  MCP["MCP tool server<br/>search · fare rules · hold · propose"]
  SR["Search & Pricing<br/>C++ gRPC in Phase 2"]
  BK["Booking service<br/>holds · idempotency · saga"]
  RD[("Redis<br/>seat holds · offers<br/>rate limits · cache")]
  PG[("PostgreSQL<br/>bookings · outbox<br/>fare rules + pgvector")]
  SSE["Live updates (SSE)<br/>seats · booking outcomes"]

  WEB -->|REST| GW
  GW --> AG
  GW -->|search and book without AI| SR
  GW --> BK
  AG -->|prompt + tools| LLM
  AG -->|tool calls| MCP
  AG -->|fare-rule search| PG
  MCP --> SR
  MCP --> BK
  SR --> RD
  BK -->|atomic seat hold| RD
  BK -->|booking + outbox| PG
  AG -.->|agent steps, streamed in the chat response| WEB
  SSE -.->|seats · booking outcomes| WEB
```

### 2. Event backbone (asynchronous)

```mermaid
flowchart LR
  BK["Booking service<br/>saga orchestrator"]
  K{{"Kafka"}}
  PAY["Payment - mock<br/>authorize · capture · refund"]
  TKT["Ticketing"]
  NOT["Notifications"]
  SSE["Live service → browsers<br/>every copy listens to every event"]
  DIS["Disruption & rebooking<br/>Phase 2"]
  PRV["GDPR erasure<br/>Phase 2"]
  SIM["Simulator<br/>traffic bots · disruption injector"]

  BK -.->|outbox relay| K
  K -.->|commands| PAY
  K -.->|commands| TKT
  PAY -.->|results| K
  TKT -.->|results| K
  K -.->|results| BK
  K -.-> NOT
  K -.->|inventory.events · booking.events| SSE
  K -.->|flight.status| DIS
  K -.-> PRV
  SIM -.->|flight.status| K
```

The airline side (schedules, seat inventory, pricing, delays) is **simulated**, so failures and flash sales can be triggered on demand. Everything downstream is real: concurrency, events, sagas and the AI agent.

## End-to-end request flow

A user asks the agent: *"Window seat Bangalore to Goa on Friday under ₹6k."*

### Part 1: the agent finds and holds a seat

```mermaid
sequenceDiagram
  autonumber
  actor U as User
  participant W as React app
  participant A as AI Agent
  participant L as LLM
  participant M as MCP tools
  participant S as Search & Pricing
  participant B as Booking
  participant R as Redis
  participant P as Postgres

  U->>W: Window seat BLR to GOI Friday under ₹6k
  W->>A: POST /agent/chat - budget ₹6,000 set by the app, not read from the chat
  A->>L: system rules + history + tool list
  L-->>A: call search_flights
  A->>M: search_flights(BLR, GOI, Fri) - MCP, with the chat session in the metadata
  M->>S: search
  S-->>M: flights with fare and seats left
  M-->>A: tool result, back to the LLM
  A->>M: search_fare_rules(question)
  M->>P: pgvector search
  Note over A,M: The ids of the sections read are remembered: an answer citing any other section is blocked.
  A->>M: hold_seats(TP105, [14A])
  M->>M: within budget? one hold per chat?
  M->>B: POST /holds with Idempotency-Key
  B->>R: hold every seat or none - Lua script, 10-minute TTL
  B-->>M: hold_id, expires_at
  A->>M: propose_booking(hold_id, passenger)
  M->>M: re-check hold and budget, store a proposal
  M-->>A: "waiting for the traveller" - no proposal id
  A-->>W: reply + proposal card (id, seats, total, expiry)
  Note over A,B: No tool books or pays. Only the traveller's Confirm does.
```

### Part 2: the user confirms and the saga books it

```mermaid
sequenceDiagram
  autonumber
  actor U as User
  participant W as React app
  participant A as AI Agent
  participant B as Booking
  participant P as Postgres
  participant K as Kafka
  participant Y as Payment
  participant T as Ticketing
  participant E as Live service

  U->>W: clicks Confirm, enters card
  W->>A: POST /agent/proposals/{id}/confirm + payment token
  A->>A: proposal open? price unchanged?
  A->>B: POST /bookings, Idempotency-Key = proposal-{id}
  B->>P: save booking (PENDING) + seat rows (UNIQUE flight + seat) + AuthorizePayment in the outbox, one transaction
  B-->>K: outbox relay publishes AuthorizePayment, key = booking_id
  K->>Y: authorize payment (block the money)
  alt payment authorized
    Y-->>K: PaymentAuthorized
    K->>B: PAYMENT_AUTHORIZED
    B-->>K: IssueTicket
    K->>T: issue ticket
    T-->>K: TicketIssued
    K->>B: TICKETED
    B-->>K: CapturePayment
    K->>Y: capture (take the money)
    Y-->>K: PaymentCaptured
    K->>B: CONFIRMED
    B-->>K: BookingConfirmed
    K-->>E: BookingConfirmed (booking.events)
    E-->>W: Booked! Seat 14A
  else payment declined
    Y-->>K: PaymentDeclined
    K->>B: CANCELLED, seat rows deleted
    B-->>K: BookingCancelled + seats freed
    K-->>E: BookingCancelled, SeatsChanged free
    E-->>W: Card declined, seat released
  else ticketing fails
    T-->>K: TicketFailed
    K->>B: CANCELLED, seat rows deleted
    B-->>K: VoidPayment + BookingCancelled
    K->>Y: void (release the blocked money)
    E-->>W: Booking failed, seat released, no charge
  end
```

Key rules this flow guarantees:

- **No double-booking:** the seat hold is atomic in Redis, and every sold seat is a PostgreSQL row whose primary key is (flight, seat), written before any payment is attempted ([ADR-0003](decisions/0003-seat-holds-in-redis-with-postgres-as-final-guard.md)).
- **No lost events:** a state change and the command it causes are written in one database transaction (transactional outbox, [ADR-0005](decisions/0005-orchestrated-saga-with-transactional-outbox.md)).
- **No harm from duplicates:** Kafka delivers at least once, so every step is idempotent: the saga moves a booking only from the expected status, and payment and ticketing answer a repeated command with the outcome they saved ([ADR-0006](decisions/0006-kafka-delivery-at-least-once-with-dead-letters.md)).
- **No charge without a ticket:** payment is authorized first and captured only after the ticket is issued; if ticketing fails, the authorization is voided.
- **No booking without consent:** no MCP tool books or pays. The agent proposes; only the traveller's Confirm, with the payment token from the card form, creates the booking. The model never sees the proposal id, and the proposal id is the booking's Idempotency-Key, so a double click books once ([ADR-0009](decisions/0009-agent-mcp-tools-traveller-confirms.md)).
- **No spending above the budget:** the budget is set by the app and checked in the tools when holding and when proposing, whatever the prompt says.

## Deployment and observability

- **Local mode:** every service in one process, no Docker (see below).
- **Full mode:** each service in its own container with Kafka, Redis and PostgreSQL, behind nginx as the single address (`docker compose up`, [ADR-0013](decisions/0013-containers-one-dockerfile-compose-nginx.md)).
- **CI:** GitHub Actions runs lint and tests on every push, plus integration tests against real infrastructure, and the agent's exam against a real model on demand.
- **Phase 2:** OpenTelemetry traces one booking across all services; metrics in Prometheus and Grafana.
- **Phase 3:** Kubernetes with Helm, deployed by ArgoCD (GitOps), infrastructure on Azure via Terraform.

## Two run modes, same code

Services never talk to infrastructure directly. They depend on **ports** (interfaces), and an **adapter** is chosen at startup with `APP_MODE` ([ADR-0001](decisions/0001-ports-and-adapters-with-two-run-modes.md)).

| Port | `local` (one process, no Docker) | `full` (separate services) |
|---|---|---|
| EventBus | In-memory asyncio queues | Kafka |
| Seat holds | fakeredis (same Lua scripts) | Redis |
| Database | SQLite | PostgreSQL |
| Vector search | In-memory vectors (NumPy) + BM25 | pgvector (HNSW) + Postgres full-text search |
| LLM | Scripted model (tests) or any OpenAI-compatible API (Gemini, OpenAI) | Any OpenAI-compatible API, or Ollama on the machine |

Local mode hides network problems (redelivery, latency, partitions), so the full-mode adapters are tested against real Kafka, Redis and PostgreSQL in CI.

Each mode has a small launcher that picks the adapters and starts the services:

| Launcher | Runs | Adapters |
|---|---|---|
| `backend/apps/monolith` (`trippilot_monolith.main`) | booking, payment, ticketing, the agent and live updates in one process; also serves the built web app at `/` | in-memory bus, one SQLite file per service, fakeredis, in-memory vectors |
| `backend/services/<name>` (`trippilot_<name>.main`) | one service per process | Kafka, its own PostgreSQL database, Redis (booking), pgvector (agent); the agent calls booking over HTTP (`BOOKING_URL`) |

Kafka topics, keyed by `booking_id`:

| Topic | Messages | Written by | Read by |
|---|---|---|---|
| `payment.commands` | AuthorizePayment, CapturePayment, VoidPayment | booking (outbox) | payment |
| `payment.events` | PaymentAuthorized, PaymentDeclined, PaymentCaptured, PaymentVoided | payment | booking |
| `ticketing.commands` | IssueTicket | booking (outbox) | ticketing |
| `ticketing.events` | TicketIssued, TicketFailed | ticketing | booking |
| `booking.events` | BookingConfirmed, BookingCancelled | booking (outbox) | live (listen); notifications later |
| `inventory.events` (keyed by flight) | SeatsChanged: seats, held/booked/free, when a hold ends | booking: holds and releases directly (best effort); booked and freed seats through the outbox | live (listen) |
| `<topic>.dead-letter` | messages that failed 3 times | any consumer | operators |

## Status

| Component | Status |
|---|---|
| Event model + EventBus port, in-memory adapter | Done |
| Local-mode app (`backend/apps/monolith`) | Done |
| CI (lint + tests, integration tests on real PostgreSQL + Redis + Kafka) | Done |
| Simulated airline schedule (8 airports, 2 airlines, A320 seat maps) | Done |
| Booking + seat holds + idempotency | Done |
| Saga (payment + ticketing services), outbox, Kafka adapter, full-mode launchers | Done |
| Traffic simulator, k6 flash-sale test (smoke run in CI) | Done |
| Fare-rule search (RAG retrieval): rule book, MiniLM embeddings, pgvector, retrieval evaluation | Done |
| AI agent: MCP tools (read-only public server at `/mcp/`), guardrails in code, proposals the traveller confirms, any OpenAI-compatible model | Done |
| Agent exam: 20 scenarios against a real model, graded in code, on demand in CI ([ADR-0010](decisions/0010-agent-exam-graded-in-code-gated-on-safety.md)); Ollama comparison guide | Done |
| Repository split into `backend/` and `frontend/`; the backend serves the web app ([ADR-0011](decisions/0011-backend-and-frontend-folders-backend-serves-the-web-app.md)) | Done |
| Web app (React): search, live seat map, checkout, live booking outcome, agent chat with streamed steps; live updates over SSE with broadcast listeners ([ADR-0012](decisions/0012-live-updates-sse-broadcast-snapshot-plus-changes.md)) | Done |
| Full mode in containers (Docker Compose, nginx), with a smoke test, flash sale and failure drills in CI ([ADR-0013](decisions/0013-containers-one-dockerfile-compose-nginx.md)) | Done |
| k6 numbers on the full stack, demo | Next |
