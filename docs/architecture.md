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
    SSE["SSE gateway<br/>live steps · seats · prices"]
  end

  subgraph CORE["Request services"]
    AG["AI Agent<br/>guardrails · approval tokens"]
    MCP["MCP tool server<br/>search · fare rules · hold · book"]
    SR["Search & Pricing<br/>C++ gRPC in Phase 2"]
    BK["Booking service<br/>holds · idempotency · saga orchestrator · outbox"]
  end

  subgraph AI["AI"]
    LLM["LLM<br/>hosted model / Ollama"]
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
  AG -.->|agent steps| SSE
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
  K -.->|inventory.changed| SSE
  PAY -.-> K
  TKT -.-> K

  SEED --> PG
  INJ -.->|flight.status| K
  CI -->|deploys| K8S
```

## Zoomed-in views

Two closer views of the same system.

### 1. Request path (synchronous)

```mermaid
flowchart LR
  WEB["React web app<br/>search · seat map · AI chat"]
  GW["API Gateway<br/>TLS · JWT · rate limits"]
  AG["AI Agent<br/>guardrails · approval tokens"]
  LLM["LLM<br/>hosted model / Ollama"]
  MCP["MCP tool server<br/>search · fare rules · hold · book"]
  SR["Search & Pricing<br/>C++ gRPC in Phase 2"]
  BK["Booking service<br/>holds · idempotency · saga"]
  RD[("Redis<br/>seat holds · offers<br/>rate limits · cache")]
  PG[("PostgreSQL<br/>bookings · outbox<br/>fare rules + pgvector")]
  SSE["SSE gateway<br/>live updates"]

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
  AG -.->|agent steps| SSE
  SSE -.->|steps · seats · prices| WEB
```

### 2. Event backbone (asynchronous)

```mermaid
flowchart LR
  BK["Booking service<br/>saga orchestrator"]
  K{{"Kafka"}}
  PAY["Payment - mock<br/>authorize · capture · refund"]
  TKT["Ticketing"]
  NOT["Notifications"]
  SSE["SSE gateway → browser"]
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
  K -.->|inventory.changed| SSE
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
  W->>A: POST /agent/chat - JWT checked at the gateway
  A->>L: user request + tool list
  L-->>A: call search_flights
  A->>M: search_flights(BLR, GOI, Fri)
  M->>S: search
  S->>R: cached results?
  S-->>A: offers with offer_id, price, expiry
  A->>M: get_fare_rules(offer)
  M->>P: pgvector + full-text search
  A-->>W: streams steps over SSE - found 3 options
  A->>M: hold_seat(offer, 14A)
  M->>B: POST /holds with Idempotency-Key
  B->>R: SET hold NX with TTL - atomic
  B-->>A: held for 10 minutes
  A-->>W: confirmation card - price, seat, rules
  Note over A,B: The agent can hold a seat but cannot book. Booking needs the user's click.
```

### Part 2: the user confirms and the saga books it

```mermaid
sequenceDiagram
  autonumber
  actor U as User
  participant W as React app
  participant B as Booking
  participant P as Postgres
  participant K as Kafka
  participant Y as Payment
  participant T as Ticketing
  participant E as SSE gateway

  U->>W: clicks Confirm
  W->>B: POST /bookings/confirm + approval token
  B->>B: verify token is bound to this booking + amount
  B->>P: save booking + seat rows (UNIQUE flight + seat) + outbox row in one transaction
  B-->>K: BookingCreated via outbox relay
  K->>Y: authorize payment, key = booking_id
  alt payment authorized
    Y-->>K: PaymentAuthorized
    K->>B: payment authorized
    B-->>K: TicketRequested
    K->>T: issue ticket
    T-->>K: TicketIssued
    K->>B: ticket issued
    B-->>K: CapturePayment
    K->>Y: capture money
    B->>P: status CONFIRMED
    K-->>E: booking.confirmed + inventory.changed
    E-->>W: Booked! Seat 14A
  else payment declined or a later step fails
    K->>B: failure event
    B-->>K: compensations - void or refund, release seat
    B->>P: status CANCELLED
    K-->>E: booking.cancelled
    E-->>W: Booking failed, seat released, no charge
  end
```

Key rules this flow guarantees:

- **No double-booking:** the seat hold is atomic in Redis, and every sold seat is a PostgreSQL row whose primary key is (flight, seat), written before any payment is attempted ([ADR-0003](decisions/0003-seat-holds-in-redis-with-postgres-as-final-guard.md)).
- **No lost events:** the booking and its event are written in one database transaction (transactional outbox).
- **No charge without a ticket:** payment is authorized first and captured only after the ticket is issued.
- **No booking without consent:** the agent can only hold seats. Booking needs a one-time approval token created by the user's click.

## Deployment and observability

- **Local mode:** every service in one process, no Docker (see below).
- **Full mode:** each service in its own container with Kafka, Redis and PostgreSQL (Docker Compose).
- **CI:** GitHub Actions runs lint and tests on every push, plus integration tests against real infrastructure.
- **Phase 2:** OpenTelemetry traces one booking across all services; metrics in Prometheus and Grafana.
- **Phase 3:** Kubernetes with Helm, deployed by ArgoCD (GitOps), infrastructure on Azure via Terraform.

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
| CI (lint + tests, integration tests on real PostgreSQL + Redis) | Done |
| Simulated airline schedule (8 airports, 2 airlines, A320 seat maps) | Done |
| Booking + seat holds + idempotency | Done |
| Saga, outbox, Kafka adapter | Next |
| AI agent, MCP tools, fare-rule search, evals | Planned |
| React UI, Docker Compose | Planned |
