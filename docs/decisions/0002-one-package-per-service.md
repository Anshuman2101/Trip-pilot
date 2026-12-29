# ADR-0002: One Python package per service in a monorepo

**Status:** Accepted

## Context

The services (booking, payment, ticketing, agent) live in one repository. They could share one Python package with a module per service, or each be its own package.

## Decision

- Each service is a **separate installable package** with its own `pyproject.toml` (e.g. `services/booking`).
- Shared contracts (event model, ports, local adapters) live in `libs/common` (`trippilot-common`), which every service depends on.
- `apps/monolith` depends on all service packages and wires them together for local mode.
- One repository (monorepo) with one CI pipeline.

## Consequences

- **The package boundary enforces the service boundary**: a service can only import another's code if it declares it as a dependency, so accidental coupling is visible.
- Each service declares only the dependencies it needs, which keeps its Docker image small.
- More setup than a single package: one `pyproject.toml` per service, and editable installs for local development (`requirements-dev.txt`).
- Changes to `libs/common` can affect every service, so it is kept small: contracts only, no business logic.

## Alternatives considered

- **One package, one module per service**: less setup, but nothing stops one service importing another's internals; boundaries erode over time unless enforced with extra tooling.
- **One repository per service**: realistic for large teams, but cross-service changes need several pull requests. Too much overhead for one developer.
