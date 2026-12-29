# TripPilot

**An AI travel-booking platform built on an event-driven backend.**

> *"Plan a 3-day Goa trip under ₹20k, window seat, back by Sunday night."*
> An AI agent searches flights, holds a seat and books it after you confirm.
> Underneath, an event-driven booking system that never double-books, even under a flash-sale load.

> **Status:** Step 0 of 4. Monorepo skeleton, event bus and CI are in place; booking, payments and the agent are being built next.

## Highlights (planned)

- **No double-booking under load**: atomic Redis seat holds + database constraints, proved with a k6 flash-sale test.
- **Saga + outbox over Kafka**: booking → payment → ticketing, with automatic compensation when a step fails.
- **AI agent with MCP tools**: searches and books flights, requires human approval before payment, measured by an evaluation suite.
- **Hybrid search over fare rules**: pgvector (meaning) + Postgres full-text search (keywords), with cited answers.
- **Runs with or without Docker**: the same code runs as one process (local mode) or as separate services on Kafka, Redis and PostgreSQL (full mode).

## Architecture

See [docs/architecture.md](docs/architecture.md) for the design and [docs/decisions](docs/decisions) for the reasoning behind each choice.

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

## Repository layout

```
libs/common/     shared contracts: events, ports (interfaces), local-mode adapters
apps/monolith/   local mode: every service in one process on an in-memory event bus
services/        booking, payment, ticketing, agent (one package each, added step by step)
docs/            architecture, decisions (ADRs), setup guides
```

## License

[MIT](LICENSE)
