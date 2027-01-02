# Guide 02: Run the integration tests against real Kafka, Redis and PostgreSQL

CI runs these on every push. Run them yourself when you change an adapter (Kafka bus, Redis holds, SQL) and want the answer before pushing. Needs Docker ([guide 00](00-setup.md)).

## 1. Start the infrastructure

The same images and settings as CI ([`.github/workflows/ci.yml`](../../.github/workflows/ci.yml)):

```bash
docker run -d --name tp-postgres -p 5432:5432 \
  -e POSTGRES_USER=trippilot -e POSTGRES_PASSWORD=trippilot -e POSTGRES_DB=trippilot pgvector/pgvector:pg16
docker run -d --name tp-redis -p 6379:6379 redis:7
docker run -d --name tp-kafka -p 9092:9092 apache/kafka:3.9.2
```

On Windows PowerShell, put each command on one line (or replace `\` with a backtick).

Wait until all three are up (Kafka takes about 10 s):

```bash
docker exec tp-postgres pg_isready -U trippilot        # "accepting connections"
docker exec tp-redis redis-cli ping                     # PONG
docker exec tp-kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list
```

The last command prints nothing on a fresh broker, without an error.

## 2. Point the tests at it

```bash
export TEST_DATABASE_URL=postgresql+asyncpg://trippilot:trippilot@localhost:5432/trippilot
export TEST_REDIS_URL=redis://localhost:6379/0
export TEST_KAFKA_BOOTSTRAP_SERVERS=localhost:9092
```

PowerShell:

```powershell
$env:TEST_DATABASE_URL = "postgresql+asyncpg://trippilot:trippilot@localhost:5432/trippilot"
$env:TEST_REDIS_URL = "redis://localhost:6379/0"
$env:TEST_KAFKA_BOOTSTRAP_SERVERS = "localhost:9092"
```

## 3. Run them

From `backend/`, with the venv active:

```bash
pytest -m integration          # only the real-infrastructure tests (as in CI)
pytest                         # everything: local and real
```

**Expected:** `46 passed` for `pytest -m integration` (more as later steps add tests). A full run takes about 2 minutes; most of it is Kafka consumer groups joining.

The tests wipe the `trippilot` database's tables and Redis database 0 before each test. Don't point them at data you want to keep.

## 4. Look inside while a test runs (optional)

```bash
docker exec tp-kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list
docker exec -it tp-postgres psql -U trippilot -c "select booking_id, status, cancel_reason from bookings;"
docker exec -it tp-postgres psql -U trippilot -c "select type, published_at from outbox order by id;"
```

Each test uses its own topic prefix (`test-1a2b3c4d.payment.commands`, ...) so runs don't see each other's messages.

## 5. Clean up

```bash
docker rm -f tp-postgres tp-redis tp-kafka
```

## Troubleshooting

| Problem | Fix |
|---|---|
| Every real test is `SKIPPED` | The `TEST_*` variables aren't set in this terminal. |
| `connection refused` on 5432 / 6379 / 9092 | The container isn't running (`docker ps`) or another program uses the port. Stop it, or map another port (`-p 5433:5432`) and change the URL. |
| Kafka tests time out after 30-60 s | The broker isn't ready yet, or its advertised address isn't `localhost:9092`. Run the `kafka-topics.sh --list` check above. |
| `password authentication failed` | An older `tp-postgres` container with another password exists. Remove it and start again. |
