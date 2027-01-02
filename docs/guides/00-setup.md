# Guide 00: Set up a fresh machine

Use this on any machine that can run Docker (e.g. a personal laptop). Later guides assume these steps are done.

## 1. Install the tools

| Tool | Version | Check with | Needed for |
|---|---|---|---|
| Git | any recent | `git --version` | everything |
| Python | 3.12 | `python --version` | everything |
| Docker Desktop (or Docker Engine) | any recent | `docker run hello-world` | full mode (guides 01, 02, 04) |
| Node.js | 22.12 or newer (LTS) | `node --version` | the web app (`frontend/`) |
| Ollama | any recent | `ollama --version` | local LLM (guide 03) |
| k6 | any recent | `k6 version` | load test (guide 04) |

On Windows, install Docker Desktop with the **WSL 2** backend. Start Docker Desktop once before running `docker run hello-world`.

## 2. Get the code

```bash
git clone https://github.com/Anshuman2101/Trip-pilot.git
cd Trip-pilot
```

## 3. Create the Python environment

The backend (all the Python code) lives in `backend/`; every Python command runs from there.

```bash
cd backend
python -m venv .venv
```

Activate it:

- Windows (PowerShell): `.venv\Scripts\Activate.ps1`
- macOS/Linux: `source .venv/bin/activate`

Install all packages (editable, so code changes apply immediately):

```bash
pip install -r requirements-dev.txt
```

## 4. Create your `.env`

Still in `backend/`:

```bash
cp .env.example .env        # Windows PowerShell: Copy-Item .env.example .env
```

Leave `APP_MODE=local` for now. `.env` is git-ignored: put secrets (API keys, tokens) only here.

## 5. Verify

```bash
ruff check .
pytest
```

**Expected:** `All checks passed!` and every test passing (e.g. `67 passed, 46 skipped`). The skipped ones are the same tests on real PostgreSQL, Redis and Kafka; CI runs them, and [guide 02](02-integration-tests.md) shows how to run them yourself.

Start local mode:

```bash
uvicorn trippilot_monolith.main:create_app --factory --reload
```

Open http://127.0.0.1:8000/health. **Expected:**

```json
{"status": "ok", "mode": "local", "services": ["booking", "payment", "ticketing"]}
```

The agent joins `services` in Step 3.

## 6. Build the web app

```bash
cd ../frontend
npm ci               # exactly the versions in package-lock.json
npm test             # expected: every test passing
npm run build        # writes frontend/dist
```

Restart the backend (step 5) and open http://127.0.0.1:8000/: it serves the web app and the API together.

## Troubleshooting

| Problem | Fix |
|---|---|
| `python` opens the Microsoft Store (Windows) | Install Python from python.org and tick "Add python.exe to PATH", or use `py -3.12` instead of `python`. |
| `Activate.ps1 cannot be loaded because running scripts is disabled` | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once. |
| `ModuleNotFoundError: trippilot_common` | The venv isn't active, or `pip install -r requirements-dev.txt` wasn't run from `backend/`. |
| `docker: command not found` / cannot connect to the Docker daemon | Start Docker Desktop and wait until it says "running". |
| SSL certificate errors during `pip install` behind a corporate proxy | Set `REQUESTS_CA_BUNDLE` / `SSL_CERT_FILE` in `.env` to your proxy's root certificate (`.pem`). |

## Next guides

| Guide | Available after |
|---|---|
| 01: [Run the full stack with Docker Compose](01-run-full-stack.md) | Step 4 (ready) |
| 02: [Run integration tests against real Kafka/Redis/Postgres](02-integration-tests.md) | Step 2 (ready) |
| 03: Use a local LLM with Ollama and run the agent evals | Step 3 |
| 04: [Load test with k6 and record the numbers](04-load-test.md) | Step 2 (ready; full mode: start the stack with guide 01) |
| 05: [The personal-laptop session, in order](05-laptop-session.md): run, measure, compare models, record the demo | Step 4 (ready) |
