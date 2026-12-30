# Architecture

## System overview

Solid arrows are synchronous calls (HTTP, gRPC, MCP). Dotted arrows are asynchronous events through Kafka. Parts marked *Phase 2* or *Phase 3* are planned.

```mermaid
flowchart TB
  subgraph CL["1 · Clients"]
    WEB["React web app<br/>search · seat map · AI chat"]
    MCPC["External MCP clients<br/>Claude Desktop · VS Code"]
  end

  subgraph EDGE["2 · Edge"]
    CDN["Static hosting / CDN<br/>React build"]
    GW["API Gateway / Ingress<br/>TLS · JWT auth · rate limiting"]
    SSE["Realtime gateway - SSE<br/>agent steps · live seats & prices"]
  end

  subgraph SVC["3 · Application services"]
    AG["AI Agent service<br/>LLM orchestration · guardrails · approval tokens"]
    MCP["MCP tool server<br/>search · fare rules · hold · book · cancel"]
    SR["Search & Pricing<br/>Python now, C++ gRPC in Phase 2"]
    BK["Booking service<br/>saga orchestrator · inventory · idempotency · outbox relay"]
    PAY["Payment service - mock<br/>tokenization · authorize / capture"]
    TKT["Ticketing service"]
    NOT["Notification service"]
    DIS["Disruption & rebooking<br/>Phase 2"]
    PRV["Privacy / GDPR erasure<br/>Phase 2"]
  end

  K{{"Kafka<br/>booking · payment · ticket · inventory.changed<br/>flight.status · erasure · dead-letter"}}

  subgraph DATA["4 · Data"]
    PG[("PostgreSQL<br/>bookings · seats · outbox · idempotency keys<br/>fare rules + pgvector + full-text")]
    RD[("Redis<br/>seat holds with TTL · offers · rate limits · search cache")]
  end

  subgraph AI["5 · AI"]
    LLM["LLM provider<br/>hosted model / Ollama"]
    EMB["Embedding model<br/>all-MiniLM-L6-v2, local CPU"]
  end

  subgraph SIM["6 · Simulated airline world"]
    SEED["Seed data<br/>airports · routes · schedules · seat maps"]
    BOTS["Traffic bots<br/>other passengers"]
    INJ["Disruption & chaos injector"]
  end

  subgraph OPS["7 · Platform & observability"]
    OTEL["OpenTelemetry → Prometheus · Grafana · traces<br/>Phase 2"]
    CICD["GitHub Actions → registry → ArgoCD → Kubernetes + Helm<br/>Azure via Terraform · Phase 3"]
  end

  WEB --> CDN
  WEB -->|REST| GW
  SSE -.->|SSE stream| WEB
  MCPC -->|MCP| MCP

  GW -->|rate limit| RD
  GW --> AG
  GW --> SR
  GW --> BK

  AG -->|prompt + tools| LLM
  AG -->|embed query| EMB
  AG -->|hybrid search| PG
  AG -->|MCP| MCP
  AG -.->|agent steps| SSE
  MCP --> SR
  MCP --> BK

  SR --> RD
  SR --> PG
  BK -->|atomic hold| RD
  BK -->|booking + outbox in one transaction| PG
  BK -.->|outbox relay| K

  K -.-> PAY
  K -.-> TKT
  K -.-> NOT
  K -.-> DIS
  K -.-> PRV
  K -.-> BK
  K -.->|inventory.changed| SSE
  PAY -.-> K
  TKT -.-> K
  DIS -.-> K
  PRV --> PG

  SEED --> PG
  BOTS -->|REST| GW
  INJ -.->|flight.status| K

  SVC -.->|telemetry| OTEL
  CICD -->|deploys| SVC
```

The airline side (schedules, seat inventory, pricing, delays) is **simulated**, so failures and flash sales can be triggered on demand. Everything downstream is real: concurrency, events, sagas and the AI agent.

## End-to-end request flow

A user asks the agent: *"Window seat Bangalore to Goa on Friday under ₹6k."*

```mermaid
sequenceDiagram
  autonumber
  actor U as User
  participant W as React app
  participant G as API Gateway
  participant A as AI Agent
  participant L as LLM
  participant M as MCP tools
  participant S as Search & Pricing
  participant B as Booking
  participant R as Redis
  participant P as Postgres
  participant K as Kafka
  participant Y as Payment
  participant T as Ticketing
  participant E as SSE gateway

  U->>W: Window seat BLR to GOI Friday under ₹6k
  W->>G: POST /agent/chat with JWT
  G->>R: rate limit check
  G->>A: forward request
  A->>L: user request + tool list
  L-->>A: call search_flights
  A->>M: search_flights(BLR, GOI, Fri)
  M->>S: search
  S->>R: cached results?
  S-->>A: offers with offer_id, price, expiry
  A->>M: get_fare_rules(offer)
  M->>P: pgvector + full-text search
  A-->>E: agent steps
  E-->>W: Found 3 options under ₹6k
  A->>M: hold_seat(offer, 14A)
  M->>B: POST /holds with Idempotency-Key
  B->>R: SET hold NX with TTL - atomic
  B-->>A: held for 10 minutes
  A-->>W: confirmation card - price, seat, rules
  U->>W: clicks Confirm
  W->>G: POST /bookings/confirm
  G->>B: one-time approval token bound to booking + amount
  B->>P: save booking + outbox row in one transaction
  B-->>K: BookingCreated via outbox relay
  K->>Y: authorize payment, key = booking_id
  Y-->>K: PaymentAuthorized
  K->>B: payment authorized
  B->>P: confirm seat - UNIQUE flight + seat
  B-->>K: TicketRequested
  K->>T: issue ticket
  T-->>K: TicketIssued
  K->>B: ticket issued
  B-->>K: CapturePayment
  K->>Y: capture money
  B->>P: status CONFIRMED
  K-->>E: booking.confirmed + inventory.changed
  E-->>W: Booked! Seat 14A
  Note over B,Y: Any failure runs compensation in reverse - void or refund payment, release seat, mark CANCELLED
```

Key rules this flow guarantees:

- **No double-booking:** the seat hold is atomic in Redis, and the final confirmation is guarded by a unique constraint in PostgreSQL.
- **No lost events:** the booking and its event are written in one database transaction (transactional outbox).
- **No charge without a ticket:** payment is authorized first and captured only after the ticket is issued.
- **No booking without consent:** the agent can only hold seats. Booking needs a one-time approval token created by the user's click.

## Two run modes, same code

Services never talk to infrastructure directly. They depend on **ports** (interfaces), and an **adapter** is chosen at startup with `APP_MODE` ([ADR-0001](decisions/0001-ports-and-adapters-with-two-run-modes.md)).

| Port | `local` (one process, no Docker) | `full` (separate services) |
|---|---|---|
| EventBus | In-memory asyncio queues | Kafka |
| Seat holds | fakeredis (same Lua scripts) | Redis |
| Database | SQLite | PostgreSQL |
| Vector search | In-memory vectors + BM25 | pgvector + Postgres full-text search |
| LLM | Scripted fake / hosted model | Local (Ollama) or hosted model |

Local mode hides network problems (redelivery, latency, partitions), so the full-mode adapters are tested against real Kafka, Redis and PostgreSQL in CI.

## Status

| Component | Status |
|---|---|
| Event model + EventBus port, in-memory adapter | Done |
| Local-mode app (`apps/monolith`) | Done |
| CI (lint + tests) | Done |
| Booking + seat holds + idempotency | Next |
| Saga, outbox, Kafka adapter | Planned |
| AI agent, MCP tools, fare-rule search, evals | Planned |
| React UI, Docker Compose | Planned |
