# ADR-0001: Ports and adapters with two run modes

**Status:** Accepted

## Context

The system uses Kafka, Redis and PostgreSQL. Requiring all of them (and Docker) for every test run and demo makes development slow and ties the code to specific infrastructure.

## Decision

- Business code depends only on **ports** (Python `Protocol` interfaces such as `EventBus`), never on Kafka/Redis/Postgres clients directly.
- Each port gets two **adapters**: a local one (in-memory, fakeredis, SQLite) and a full one (Kafka, Redis, PostgreSQL).
- `APP_MODE=local` runs every service in **one process** (`apps/monolith`) on an in-memory event bus. `APP_MODE=full` runs each service separately on real infrastructure.

## Consequences

- Tests and demos run anywhere with only Python installed.
- Whether to deploy as a monolith or as microservices becomes a deployment choice, not a rewrite.
- Services can only communicate through events, which keeps their boundaries clean.
- Local mode does **not** show real-world failures (redelivery, network latency, partitions). Full-mode adapters must be tested against real infrastructure in CI.
- Each new port needs two adapters, which is more code.

## Alternatives considered

- **Call Kafka/Redis/Postgres directly and always use Docker**: simpler code, but every test needs the full stack.
- **Mock the clients in tests**: brittle, and doesn't give a runnable local demo.
