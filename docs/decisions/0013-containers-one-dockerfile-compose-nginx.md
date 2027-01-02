# ADR-0013: Full mode in containers: one Dockerfile, Docker Compose, nginx in front

**Status:** Accepted

## Context

Full mode is five Python services plus Kafka, PostgreSQL and Redis. Until now it only ran inside CI's tests: nobody could start it, open it in a browser or load test it. It needs to start with one command, on any machine with Docker, with the same versions everywhere, and something has to give the browser one address although three services answer its requests.

## Decision

- **One Dockerfile, one image per service.** The build argument `SERVICE` picks the package to install, so each image holds only that service and its dependencies.
  - Builds have stages: compilers, npm and source code stay behind, and only the installed packages are copied into the final image.
  - The process runs as a user without root rights.
  - The agent's image carries the embedding model (checked against its SHA-256 during the build), so a container starts without downloading it.
- **nginx is the only published address.** It sends each API path to its service and everything else to `live`, whose image carries the built web app. There is still no separate frontend deployment ([ADR-0011](0011-backend-and-frontend-folders-backend-serves-the-web-app.md)).
  - Buffering is off for live streams, so each event passes through at once.
  - nginx asks Docker's DNS again every 10 s, so copies can be added or replaced while it runs. It gives up on a dead copy after 2 s and normally tries the next one.
- **Start when ready, not when started.** PostgreSQL, Redis and Kafka have health checks, and a service starts only when the ones it needs are healthy. nginx waits for all services.
- **One PostgreSQL server, one database per service**, so no service can read another's tables by accident.
- **PostgreSQL's data and Kafka's log are on volumes.** A booking halfway through its saga has its next command in Kafka, already marked as sent in the outbox. If `docker compose down` deleted Kafka's log, that booking would stay unfinished for good.
- **Secrets arrive when a container starts.** Compose passes the git-ignored `backend/.env` to the agent only. `.dockerignore` keeps `.env` files out of every build.
- **Exact versions.** `backend/constraints.txt` pins every Python package for CI and the images; image tags are pinned too.
- **CI runs the real thing.** The `stack` job lints the Dockerfile, builds and starts everything with two copies of `live`, uses it through nginx, runs the flash sale, then breaks it on purpose.

## Consequences

- `docker compose up --build --wait` starts the whole system at http://localhost:8000 ([guide 01](../guides/01-run-full-stack.md)).
- **Measured in CI** (run 24, 2 January 2027):

  | Drill | Result |
  |---|---|
  | Payment stopped, then started | The booking was accepted and stayed PENDING; it was CONFIRMED by the time payment was healthy again |
  | Kafka stopped, then started | Hold and booking accepted in 0.02 s; CONFIRMED by the time Kafka was healthy again |
  | One of two copies of `live` killed | 4 streams open again in 5.0 s, all receiving events; one was first refused with an error |
  | `down`, then `up`, with a booking halfway | CONFIRMED by the time the stack was healthy again |

- **The drills found a bug in the web app.** They passed in run 21, then failed in runs 22 and 23. Run 23 showed why: after a copy of `live` died, nginx answered one request with 504 although the other copy was healthy. The likely cause, from nginx's source: Docker's DNS drops the dead copy while nginx is still waiting for it, which leaves one copy in nginx's list, and with one copy it doesn't try another. A browser's `EventSource` reconnects after a dropped connection but gives up after an HTTP error, so that page would have had no live updates until a reload. The page now opens a new stream every 3 s until one works.
- Image sizes: booking 322 MB, payment and ticketing 312 MB, live 294 MB, agent 779 MB (ONNX Runtime and the 90 MB model).
- CI has no model key, so the agent's chat is not tested in containers; its fare-rule search on pgvector is.
- Only `live` has been run with several copies. The agent can't be: its chats are in one process's memory.
- This is one machine: one Kafka broker, one PostgreSQL server, local passwords, no TLS. It suits demos and load tests, not production.

## Alternatives considered

- **One image with every service:** one build, but every container carries the agent's model and libraries, and any change rebuilds everything.
- **A Dockerfile per service:** five near-identical files that drift apart.
- **Each service on its own port, with CORS:** the browser has to know the layout of the backend, and every service needs CORS rules.
- **A gateway written in Python:** one more service to write and scale, for what nginx does with a config file. It becomes worth it when login and rate limits need code.
- **The web app inside nginx's image:** nginx serves files faster, but the frontend becomes its own deployable again.
- **Fixed sleeps, or crashing until Kafka is up:** too short on a slow machine, wasted time on a fast one, and logs full of errors that mean nothing.
- **The key in the Dockerfile or the image:** anyone with the image can read it, and it stays in the image's history even if a later layer deletes it.
