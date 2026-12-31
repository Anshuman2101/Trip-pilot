# Diagrams by build step

How each part of TripPilot works, in the order it was built. The whole-system views (big picture, request path, event backbone, end-to-end booking) are in [architecture.md](architecture.md), and the reasons behind each choice are in the [decision records](decisions).

- [Step 1: Booking service](#step-1-booking-service)
- [Run modes and CI](#run-modes-and-ci)
- [Step 2a: Booking saga](#step-2a-booking-saga)
- [Step 2b: Traffic and load testing](#step-2b-traffic-and-load-testing)
- [Step 3a: Fare-rule search](#step-3a-fare-rule-search)

## Step 1: Booking service

Search flights, hold seats and book them, correctly even when many users click at once or a request is retried.

### Components

```mermaid
flowchart LR
  C["Client: curl, browser, later the AI agent"] -->|HTTP| API["api.py<br/>routes + input checks"]
  API --> SVC["service.py<br/>business rules"]
  SVC --> H["holds.py<br/>Redis Lua scripts"]
  SVC --> DB[("Tables from models.py<br/>SQLite or PostgreSQL")]
  H --> R[("Redis<br/>fakeredis on your laptop")]
  SEED["seed.py<br/>simulated airline"] -->|at startup| DB
  MOD["module.py<br/>wiring"] --> API
  MONO["monolith main.py"] --> MOD
```

- A Lua script holds all the requested seats or none, as one step that no other request can interrupt.
- Every sold seat is a database row keyed by (flight, seat), so the database refuses a double sale even if Redis loses a hold ([ADR-0003](decisions/0003-seat-holds-in-redis-with-postgres-as-final-guard.md)).
- [module.py](../services/booking/src/trippilot_booking/module.py) receives the database and Redis connections from outside, so the same code runs on SQLite + fakeredis or on PostgreSQL + Redis.

### One hold request through the code

```mermaid
sequenceDiagram
  autonumber
  actor U as You (curl or browser)
  participant A as api.py hold_seats()
  participant S as service.py hold_seats()
  participant D as SQLite (data/booking.db)
  participant H as holds.py hold()
  participant R as fakeredis (in memory)

  U->>A: POST /holds + Idempotency-Key
  A->>A: check body and header (1-9 seats, key present)
  A->>S: hold_seats(flight, seats, key)
  S->>S: do these seats exist on an A320?
  S->>D: does the flight exist? is any seat already sold?
  D-->>S: flight exists, nothing sold
  S->>H: hold(...)
  H->>R: run the Lua hold script
  R-->>H: ok
  H-->>S: hold id + expiry time
  S-->>A: the hold
  A-->>U: 201 Created + hold_id
```

`POST /bookings` follows the same path: one transaction saves the booking, its seats and the idempotency key, then the Redis hold is deleted. A retry with the same `Idempotency-Key` gets the original result back ([ADR-0004](decisions/0004-idempotency-keys.md)).

## Run modes and CI

### What runs on every push

```mermaid
flowchart TB
  P["git push to main"] --> GH["GitHub reads .github/workflows/ci.yml"]
  GH --> J1["Job: python"]
  GH --> J2["Job: integration"]
  GH --> J3["Job: loadtest"]
  J1 --> A1["install the packages<br/>restore the cached embedding model"] --> A2["ruff: lint + formatting check"] --> A3["pytest: every test on SQLite,<br/>fakeredis and the in-memory bus"] --> A4["retrieval evaluation table<br/>on the run page"]
  J2 --> B0["start containers: pgvector/pgvector:pg16,<br/>redis:7, apache/kafka:3.9.2"] --> B1["install the packages"] --> B2["pytest -m integration<br/>the same tests on real infrastructure,<br/>plus the services as separate apps over Kafka"]
  J3 --> C0["install the packages and k6"] --> C1["start the monolith<br/>wait for /health"] --> C2["k6 flash sale<br/>20 buyers per second for 15 s"] --> C3["seats in the database<br/>match the responses?"]
  A4 --> OK["green tick on the commit"]
  B2 --> OK
  C3 --> OK
```

The three jobs run at the same time on fresh machines. Service containers are Docker containers that GitHub starts next to the job, so the tests reach PostgreSQL, Redis and Kafka on `localhost`.

### Full mode: one process per service

```mermaid
flowchart LR
  subgraph BP["booking process"]
    B["booking<br/>trippilot_booking.main"]
  end
  subgraph PP["payment process"]
    P["payment<br/>trippilot_payment.main"]
  end
  subgraph TP["ticketing process"]
    T["ticketing<br/>trippilot_ticketing.main"]
  end
  subgraph AP["agent process"]
    A["agent<br/>trippilot_agent.main"]
  end
  B -->|commands, through the outbox| K{{"Kafka"}}
  K --> P
  K --> T
  P -->|results| K
  T -->|results| K
  K -->|results| B
  B --> R[("Redis<br/>seat holds")]
  B --> PG1[("PostgreSQL<br/>booking database")]
  P --> PG2[("PostgreSQL<br/>payment database")]
  T --> PG3[("PostgreSQL<br/>ticketing database")]
  A --> PG4[("PostgreSQL + pgvector<br/>agent database")]
```

Local mode runs the same packages in one process ([apps/monolith](../apps/monolith/src/trippilot_monolith/main.py)) with an in-memory bus instead of Kafka, one SQLite file per service and fakeredis ([ADR-0001](decisions/0001-ports-and-adapters-with-two-run-modes.md)). Packaging each service as a container (Docker Compose) comes later.

## Step 2a: Booking saga

One booking touches three services, each with its own database, so no single transaction can cover it. The booking service runs a saga: a chain of local steps, with compensations that undo earlier steps when a later one fails ([ADR-0005](decisions/0005-orchestrated-saga-with-transactional-outbox.md)).

### Booking states

```mermaid
stateDiagram-v2
  [*] --> PENDING: POST /bookings
  PENDING --> PAYMENT_AUTHORIZED: PaymentAuthorized
  PAYMENT_AUTHORIZED --> TICKETED: TicketIssued
  TICKETED --> CONFIRMED: PaymentCaptured
  PENDING --> CANCELLED: PaymentDeclined, seats released
  PAYMENT_AUTHORIZED --> CANCELLED: TicketFailed, seats released, VoidPayment
  CONFIRMED --> [*]
  CANCELLED --> [*]
```

Payment first only blocks the money (authorize) and takes it (capture) after the ticket is issued. If ticketing fails, the block is released (void), so nobody is charged.

### Transactional outbox

```mermaid
flowchart LR
  R["POST /bookings"] --> TX
  subgraph TX["One database transaction: all or nothing"]
    B["bookings row (PENDING)"]
    S["booked_seats rows"]
    I["idempotency key"]
    O["outbox row: AuthorizePayment"]
  end
  TX --> RL["Outbox relay<br/>background task"]
  RL -->|"1. publish  2. mark published"| BUS{{"Event bus<br/>in-memory or Kafka"}}
  BUS --> P["Payment service"]
```

The message is saved in the same transaction as the booking, so a crash can't leave a saved booking that is never announced. If the relay crashes between publishing and marking, the message is sent again: never lost, but possibly delivered twice, so every handler must be idempotent ([ADR-0006](decisions/0006-kafka-delivery-at-least-once-with-dead-letters.md)).

### One booking through the saga

```mermaid
sequenceDiagram
  autonumber
  participant API as booking api.py
  participant SVC as booking service.py
  participant DB as booking database
  participant RL as booking outbox.py
  participant BUS as event bus
  participant PAY as payment module.py
  participant TKT as ticketing module.py
  participant SAGA as booking saga.py

  API->>SVC: create_booking()
  SVC->>DB: booking PENDING + seats + key + outbox(AuthorizePayment)
  SVC->>RL: notify()
  RL->>BUS: AuthorizePayment
  BUS->>PAY: handle(): save AUTHORIZED
  PAY->>BUS: PaymentAuthorized
  BUS->>SAGA: handle()
  SAGA->>DB: PENDING to PAYMENT_AUTHORIZED + outbox(IssueTicket)
  RL->>BUS: IssueTicket
  BUS->>TKT: handle(): save ticket
  TKT->>BUS: TicketIssued
  BUS->>SAGA: handle()
  SAGA->>DB: to TICKETED + outbox(CapturePayment)
  RL->>BUS: CapturePayment
  BUS->>PAY: handle(): save CAPTURED
  PAY->>BUS: PaymentCaptured
  BUS->>SAGA: handle()
  SAGA->>DB: to CONFIRMED + outbox(BookingConfirmed)
```

- Every saga move is compare-and-set ("to PAYMENT_AUTHORIZED only if still PENDING"), so a duplicate or out-of-order reply changes nothing ([saga.py](../services/booking/src/trippilot_booking/saga.py)).
- Payment and ticketing save their result per booking and answer a repeated command with the saved result.
- Local and full mode run the same steps; only the event bus differs (in-memory or Kafka).

## Step 2b: Traffic and load testing

### One simulated passenger

```mermaid
flowchart TD
  A["Pick a route and a day"] --> B["GET /flights"]
  B -->|no seats left| Z1["count: sold_out"]
  B --> C["GET /flights/id/seats"]
  C --> D["Pick 1 to 3 seats:<br/>windows near the front first"]
  D --> E["POST /holds"]
  E -->|"409: someone was faster"| Z2["count: hold_conflict"]
  E -->|201| F{"Abandon? 30%"}
  F -->|yes| G["Release the hold,<br/>or let it expire"]
  F -->|no| H["POST /bookings"]
  H -->|201| I["Booked: the saga<br/>continues in the background"]
  H -->|409| Z3["count: booking_conflict"]
```

Bots prefer window seats near the front, so they compete for the same few seats. The simulator uses only the public HTTP API, like an outside user ([traffic.py](../simulator/src/trippilot_simulator/traffic.py)).

### One k6 flash-sale run

```mermaid
sequenceDiagram
  autonumber
  participant K as k6
  participant B as Booking API
  Note over K: setup(), once
  K->>B: GET /flights BLR-GOI tomorrow: pick the emptiest flight
  K->>B: GET seat map: count seats already booked
  Note over K: every buyer, arriving at PEAK_RATE per second
  K->>B: GET seat map, pick a random free seat
  K->>B: POST /holds
  alt 201
    K->>B: POST /bookings
    K->>K: seats_sold for that seat +1
    loop every 0.5 s, up to 30 s, until CONFIRMED or CANCELLED
      K->>B: GET /bookings/id
    end
    K->>K: record saga_duration
  else 409
    K->>K: hold_conflicts +1
  end
  Note over K: teardown(), once
  K->>B: GET seat map: booked now minus booked before
  Note over K: thresholds set the exit code, handleSummary writes the report
```

Buyers arrive at a fixed rate whether or not the server keeps up (an open model), so a slow server shows up as latency instead of as fewer requests. The test reports p95 and p99 per step, and booked-to-confirmed time separately ([ADR-0007](decisions/0007-load-testing-open-model-p99-per-seat-proof.md), [flash-sale.js](../loadtest/flash-sale.js)).

### How the run proves no seat was sold twice

```mermaid
flowchart LR
  R["201 booking responses"] -->|"+1 on that seat's counter"| T["180 thresholds:<br/>each seat at most 1"]
  T --> E["k6 exit code<br/>red CI if a seat was sold twice"]
  D["Database: seats booked<br/>after minus before"] --> X{"equal to<br/>seats sold?"}
  R --> X
  X --> S["CI step: 'Database agrees: yes'"]
```

## Step 3a: Fare-rule search

The AI agent must answer fare questions only from the airlines' rules, with a citation, and say "not in the rules" otherwise. This step builds and measures the search it will use ([ADR-0008](decisions/0008-fare-rule-search-pgvector-measured-default.md)).

### Indexing at startup

```mermaid
flowchart LR
    D["10 rule documents<br/>fare_rules/docs/*.md"] -->|"split by section heading,<br/>prefix airline + fare + title"| C["53 chunks"]
    M[("MiniLM ONNX model<br/>downloaded once, SHA-256 checked")] --> E
    C --> E["Embedder<br/>tokenize, run ONNX,<br/>mean pooling, normalise"]
    E -->|"53 vectors x 384 numbers"| S{"RuleStore port"}
    S -->|local mode| L["InMemoryRuleStore<br/>NumPy matrix + BM25"]
    S -->|full mode| P[("agent PostgreSQL<br/>table fare_rule_chunks<br/>vector column + HNSW index<br/>tsvector column + GIN index")]
```

Each chunk is one rule section, with the airline, fare and section title written into its text, so "No refund" (Saver) and "Full refund" (Flexi) don't look alike to the model.

### Answering a question

```mermaid
sequenceDiagram
    participant C as Client (the agent, later)
    participant A as GET /fare-rules/search
    participant S as FareRuleSearch
    participant E as Embedder
    participant R as RuleStore
    C->>A: q = money back on Monsoon Saver?
    A->>S: search(q, scope, method=vector)
    S->>E: embed(q)
    E-->>S: 384 numbers
    S->>R: by_meaning(vector, 20, scope)
    R-->>S: nearest sections with similarity
    alt best similarity below 0.3
        S-->>A: no results
        A-->>C: found false, nothing to guess from
    else covered by the rules
        opt method = hybrid
            S->>R: by_keywords(q, 20, scope)
            S->>S: merge both rankings with RRF
        end
        S-->>A: top 5 sections
        A-->>C: found true, sections with citations
    end
```

Vector search is the default because it measured best on 59 labelled questions: the right section ranked first 97% of the time and was in the top 5 every time. Keyword and hybrid search stay available (`method=keyword` or `method=hybrid`) and are measured on every CI run ([search.py](../services/agent/src/trippilot_agent/fare_rules/search.py)).

### SQLite fix found by the load test

```mermaid
flowchart LR
    subgraph before["Before: every transaction took the write lock"]
        P1["status checks<br/>every 100 ms"] -->|BEGIN IMMEDIATE| L1(("one write lock"))
        G1["saga steps"] -->|BEGIN IMMEDIATE| L1
    end
    subgraph after["After: WAL mode, reads skip the lock"]
        P2["status checks<br/>every 0.5 s"] -->|"plain BEGIN, reads a snapshot"| DB2[("SQLite in WAL mode")]
        G2["saga steps"] -->|BEGIN IMMEDIATE| L2(("one write lock")) --> DB2
    end
```

In local mode, status checks queued for SQLite's single write lock and starved the saga. Read-only transactions now read a snapshot without the lock ([db.py](../libs/common/src/trippilot_common/db.py)); the measurements are in [ADR-0007](decisions/0007-load-testing-open-model-p99-per-seat-proof.md).
