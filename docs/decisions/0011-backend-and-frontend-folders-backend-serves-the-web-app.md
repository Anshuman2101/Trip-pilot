# ADR-0011: `backend/` and `frontend/` in one repository; the backend serves the web app

**Status:** Accepted

## Context

Step 4 adds a web app written in TypeScript (React, built with Vite). Until now the repository root held only Python: `libs/`, `services/`, `apps/`, `simulator/`, `exam/`, `tests/`, `loadtest/` and their tooling files. Adding a Node project beside them would mix two toolchains (pip, pytest and ruff; npm, Vite and ESLint) at one level, and a reader would have to guess which folder belongs to which. The web app also has to be deployed: as its own site, or together with the backend.

## Decision

- **Two top-level folders.** `backend/` holds every Python package, unchanged inside (one package per service, [ADR-0002](0002-one-package-per-service.md)), plus its tooling (`pyproject.toml`, `requirements-dev.txt`), the tests, the simulator, the exam and the k6 load test. `frontend/` holds the web app. `docs/` and `.github/` stay at the root, because they cover both.
- **Still one repository.** A change to the API and the screen that uses it is one commit, one pull request and one CI run.
- **Each side runs from its own folder:** `cd backend` for pip, pytest, uvicorn and k6; `cd frontend` for npm. The backend's relative paths (`.env`, `data/`, `models/`) resolve inside `backend/`, so no code changed in the move. CI runs its Python steps in `backend/`.
- **The backend serves the web app.** `npm run build` turns the app into static files, which the backend serves at `/`, after all its API routes. There is no separate frontend deployment. The browser gets the pages and the API from one origin, so there are no CORS rules and no second host. While the UI is being developed, Vite's dev server forwards API requests to the backend, so the browser still sees one origin. In containers (Step 4b), the backend's image is built in stages: Node builds the web app, and only the built files are copied into the Python image.
- Files were moved with `git mv`, so each file's history continues.

## Consequences

- The layout explains itself: a reviewer opens `backend/` or `frontend/`.
- There is one deployable, and the web app is released with the backend. A change to the UI alone still redeploys the backend.
- The Python server serves the static files. That is fine at this scale. At large scale, a CDN in front would cache them without any change to the build: Vite puts a hash of each file's content in its name, so the files can be cached for a long time.
- Since this decision, the paths in ADR-0001 to ADR-0010 (e.g. `services/booking`, `apps/monolith`) are relative to `backend/`.
- In full mode each service runs on its own, so the component that receives the browser's requests also serves the web app. Step 4b chooses it.

## Alternatives considered

- **Keep everything at the root:** no move, but Python packages, a Node project and the docs would sit side by side, with both toolchains' files mixed at the root.
- **Two repositories (frontend and backend):** this suits separate teams with separate releases. Here every API change would need two pull requests, kept in step by hand.
- **Deploy the web app separately** (static hosting behind a CDN, or its own nginx container): the frontend could be released without a backend deploy. But the browser would call another origin (CORS, or a gateway routing both), and there would be one more thing to deploy. That is worth it with a separate frontend team or global traffic, not here.
