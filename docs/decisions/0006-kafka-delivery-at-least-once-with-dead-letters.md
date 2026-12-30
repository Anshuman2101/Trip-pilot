# ADR-0006: Kafka delivery: at-least-once, retries, dead-letter topics

**Status:** Accepted

## Context

Full mode runs each service as its own process, talking through Kafka. Messages can be lost, duplicated or reordered unless the producer, the consumer and the handlers are set up for it. Local mode must behave the same way, so tests on the in-memory bus mean something.

## Decision

- **Key = `booking_id`.** All messages of a booking land on the same partition, so they stay in order. Different bookings are processed in parallel across partitions (3 per topic).
- **Idempotent producer** (`enable_idempotence=True`, `acks=all`): a retried send is not written twice and can't overtake a later one.
- **At-least-once consumers:** auto-commit is off. An offset is committed only after its handler finished. If the process dies first, the message is delivered again. Handlers are idempotent ([ADR-0005](0005-orchestrated-saga-with-transactional-outbox.md)).
- **Retries, then dead-letter:** a failing handler is retried twice (after 0.1 s and 0.5 s). If it still fails, the message goes to `<topic>.dead-letter` and the consumer moves on. One bad message doesn't block its partition forever, and an operator can inspect and replay it.
- **Same policy in both buses:** the in-memory bus uses the same retry and dead-letter code. One contract test suite runs on both adapters (Kafka in CI).
- One consumer per service (consumer group) reads all that service's topics. Topics are created at startup with 3 partitions and replication factor 1 (a single broker). In production they would be provisioned by infrastructure code with replication factor 3.

## Consequences

- No message is lost once its outbox row is committed; some are delivered twice. That is the price of not using distributed transactions.
- Retrying inside the consumer holds up later messages on the same partition for up to 0.6 s. Longer back-offs would need separate retry topics.
- A message is only ordered relative to messages with the same key; there is no global order, and none is needed.

## Alternatives considered

- **Exactly-once (Kafka transactions):** covers Kafka-to-Kafka processing only. Our handlers write to PostgreSQL, so they need idempotency anyway.
- **Auto-commit:** commits on a timer, possibly before the handler finished, so a crash can lose messages.
- **RabbitMQ:** fine for task queues, but Kafka keeps a replayable log, orders per key, and lets new consumers read history.
