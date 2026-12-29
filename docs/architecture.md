# Architecture

## Overview

```mermaid
flowchart LR
  UI[React chat UI] --> GW[API layer: JWT + rate limit]
  GW --> AG[AI agent + MCP tools]
  AG --> BK[Booking service]
  AG --> SR[Search service]
  AG --> RAG[Fare-rule search: pgvector + full-text]
  BK --> DB[(PostgreSQL)]
  BK --> RD[(Redis: seat holds)]
  BK -->|outbox relay| K[(Kafka)]
  K --> PAY[Payment]
  K --> TKT[Ticketing]
  K --> NOT[Notifications]
  PAY -->|result events| K
  TKT -->|result events| K
  K --> BK
```

The airline side (schedules, seat inventory, pricing, delays) is **simulated**, so failures and flash sales can be triggered on demand. Everything downstream is real: concurrency, events, sagas and the AI agent.

## Booking flow

```mermaid
sequenceDiagram
  participant U as User/Agent
  participant B as Booking
  participant R as Redis
  participant K as Kafka
  participant P as Payment
  participant T as Ticketing
  U->>B: POST /bookings (Idempotency-Key)
  B->>R: atomic seat hold (expires automatically)
  B->>B: save booking + outbox row (one DB transaction)
  B-->>K: BookingCreated
  K->>P: charge
  alt payment ok
    P-->>K: PaymentSucceeded
    K->>T: issue ticket
    T-->>K: TicketIssued
    K->>B: CONFIRMED
  else payment failed / hold expired
    P-->>K: PaymentFailed
    K->>B: compensate: release seat, CANCELLED
  end
```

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
