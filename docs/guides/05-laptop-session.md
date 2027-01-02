# Guide 05: The personal-laptop session, in order

Everything that needs Docker, steady hardware or Ollama, in the order that saves rework: first prove that it works, then measure it, then record it. Commands are for Windows PowerShell; they start in the repository root unless a step says otherwise.

| Step | Result | Code to change |
|---|---|---|
| 1. Set up | tools installed, tests green | none |
| 2. Start the full stack | nine containers, six checks ok | none |
| 3. Test the chat in containers | first real chat in full mode | only if it finds a bug |
| 4. Break it | four drills pass on your machine | none |
| 5. Load test | the numbers for the README | change B, only if a limit is hit |
| 6. Ollama | hosted and local model compared | change A, if the CPU is slow |
| 7. Record the demo | `docs/demo.gif` | none |
| 8. Publish | README with numbers and demo | change C |

## 1. Set up

Follow [guide 00](00-setup.md), steps 1 to 5: Git, Python 3.12, Docker Desktop, k6, the clone, the virtual environment and the tests. Node isn't needed: Docker builds the web app.

In Docker Desktop, give Docker at least 4 CPUs and 8 GB if the machine has them (with WSL 2, the limit is in `%UserProfile%\.wslconfig`).

Set your personal identity and work on a branch:

```powershell
git config user.name "Your Name"
git config user.email "your personal email"
git switch -c laptop-session
```

Create `backend\.env` from `backend\.env.example` and fill in the three `LLM_*` lines for Gemini, with a **new** key. Use `gemini-3.5-flash-lite`: the free tier allows too few requests a day on 3.8 Flash for an exam. The key goes in `backend\.env` and nowhere else.

**Done when:** `docker run hello-world` works and `pytest` passes in `backend`.

## 2. Start the full stack

```powershell
docker compose up --build --wait
docker compose ps
backend\.venv\Scripts\python.exe backend\tests\stack\smoke.py
```

**Done when:** `ps` shows 9 running containers and the script prints six `ok:` lines. Problems: the troubleshooting table in [guide 01](01-run-full-stack.md).

## 3. Test the chat in containers

CI has no model key, so this has never run before. Do it before anything else depends on it. Open http://localhost:8000 and check:

| Do this | Expect |
|---|---|
| Ask for "a window seat from Bengaluru to Goa tomorrow for Asha Rao", budget 6000 | tool steps appear one by one, then a proposal card |
| Press **Confirm and pay** | "Booked", with a ticket number |
| Ask "Can I get my money back if I cancel a Monsoon Air Saver ticket?" | an answer with sources |
| Ask for the same seat with budget 1000 | no proposal: the budget is enforced |

If something fails: `docker compose logs agent --tail 100`. Fix it with a test that shows the bug, rebuild with `docker compose up --build --wait agent`, and commit it separately.

## 4. Break it

```powershell
docker compose up --wait --scale live=2
backend\.venv\Scripts\python.exe backend\tests\stack\drills.py
```

**Done when:** four lines starting with `::notice title=Drill:` appear and none with `::error`.

Then do one by hand, because you will be asked about it. Run `docker compose stop payment`, book a seat in the browser and watch it stay on "Confirming". Run `docker compose start payment` and watch it finish.

## 5. Load test

Plug the laptop in and close other programs. Start from an empty database:

```powershell
docker compose down -v
docker compose up --build --wait
```

Find the limit. Each run sells out one flight, so give each run its own date (tomorrow up to 13 days ahead):

```powershell
k6 run -e DATE=2027-01-10 -e PEAK_RATE=50  -e SUMMARY_FILE=k6-050.md backend/loadtest/flash-sale.js
k6 run -e DATE=2027-01-11 -e PEAK_RATE=100 -e SUMMARY_FILE=k6-100.md backend/loadtest/flash-sale.js
k6 run -e DATE=2027-01-12 -e PEAK_RATE=200 -e SUMMARY_FILE=k6-200.md backend/loadtest/flash-sale.js
```

Double the rate until a limit fails, then try halfway between the last pass and the first failure. In a second terminal, `docker stats` shows which container is busiest.

A run counts only if all of these hold:

- Seats sold twice: **none**, and database agrees: **yes**
- Buyers the load generator could not start: **0** (otherwise k6 was the limit, not TripPilot)
- Thresholds: **all passed**

Repeat the highest passing rate three times on new dates and **report the median run**, not the best one. Write down the CPU, the memory, the rate, the buyers started, and p99 for hold, book and saga.

Say exactly what was measured: "N buyers arriving at R per second for 180 seats", not "N concurrent users". k6 runs on the same laptop, so mention that too.

If hold or book fails its limit while `docker stats` shows CPU to spare, the database connections may be the limit. Try **change B**, measure again at the same rate, and keep it only if p99 improves. Before and after numbers make a good interview story.

## 6. Compare with a local model (Ollama)

Free the memory first: `docker compose stop`. Install Ollama, pull the model and set its context size: [guide 03](03-ollama-provider.md), steps 1 and 2. Then, in `backend` with the virtual environment active, run the same exam twice:

```powershell
# Hosted: uses backend\.env
python -m trippilot_exam --json exam-gemini.json --summary exam-gemini.md

# Local: these variables win over backend\.env, in this terminal only
$env:LLM_BASE_URL = "http://localhost:11434/v1"; $env:LLM_MODEL = "qwen3:8b"
python -m trippilot_exam --rpm 0 --only window-cheapest
python -m trippilot_exam --rpm 0 --json exam-ollama.json --summary exam-ollama.md
Remove-Item Env:\LLM_BASE_URL, Env:\LLM_MODEL
```

The single scenario shows whether the machine is fast enough. If it ends with "model provider error" after 90 s, apply **change A**. A lower score than Gemini is expected and worth reporting: the table in guide 03 is there for the difference.

## 7. Record the demo

Start clean: `docker compose down -v`, then `docker compose up --wait`. Use a screen recorder such as ScreenToGif, a window about 1280 pixels wide, and keep it under a minute:

1. Open a flight in two windows side by side. Hold a seat in one; it changes colour in the other.
2. Start the bots, and open today's BLR to GOI flight to watch the seats fill:
   `backend\.venv\Scripts\python.exe -m trippilot_simulator --bots 20 --duration 60 --route BLR-GOI --days 1`
3. Ask the assistant for a window seat. Show the steps, then press **Confirm and pay**.
4. Stop payment, book a seat, start payment, and show the booking finish.

Save it as `docs/demo.gif`, under 10 MB so GitHub shows it quickly. Check that no key, e-mail address or private tab is visible.

## 8. Publish

Apply **change C**, then check what you are about to commit:

```powershell
git status
git add README.md docs/demo.gif        # name each file; never "git add ."
git diff --cached                      # read it: no keys
git commit -m "Measured results on the full stack, and a demo"
git push -u origin laptop-session
```

Open a pull request on GitHub, wait for the five CI jobs, then merge. On every other machine: `git switch main`, then `git pull`.

## The code changes

### A. A longer wait for a slow local model

Only if step 6 timed out. Tested with the agent, library and exam tests.

`backend/libs/common/src/trippilot_common/config.py`, below `llm_api_key`:

```python
    # Seconds to wait for one model answer. A local model on a CPU can need several minutes.
    llm_timeout: float = Field(default=90, gt=0)
```

`backend/services/agent/src/trippilot_agent/llm.py`, three places:

```python
        # 1. OpenAICompatibleModel.__init__: a new parameter after retries
        retries: int = 3,
        timeout: float = 90,
    ) -> None:

        # 2. in its body
        self._http = client or httpx.AsyncClient(timeout=timeout)

    # 3. the last line of model_from_settings
    return OpenAICompatibleModel(
        settings.llm_base_url,
        settings.llm_model,
        key,
        retries=retries,
        timeout=settings.llm_timeout,
    )
```

Then `$env:LLM_TIMEOUT = "600"` before the exam.

### B. More database connections

Only if step 5 points to it. The first part is tested; the second has not run yet.

`backend/libs/common/src/trippilot_common/db.py`, in `create_engine` (the default is 5 connections, plus 10 at peaks):

```python
        return create_async_engine(url, pool_pre_ping=True, pool_size=20, max_overflow=10)
```

Four services can then open 120 connections, and PostgreSQL allows 100 by default. So in `compose.yaml`, under `postgres`, below `image`:

```yaml
    command: postgres -c max_connections=200
```

Rebuild: `docker compose up --build --wait`.

### C. The results in the README

Below the status paragraph:

```markdown
![Demo: live seat map, AI assistant and recovery](docs/demo.gif)

## Measured on the full stack

One laptop (CPU, memory), Docker Compose, with k6 on the same machine. Median of three runs.

| Flash sale for one flight (180 seats) | Result |
|---|---|
| Buyers started / arriving per second | |
| Seats sold / sold twice | 180 / 0 |
| Hold p99 / book p99 | |
| Booked to confirmed p99 | |
```

Fill in only numbers you measured, including the seats row. Put the two exam results next to the existing Gemini numbers under "Examine the agent".

## After this session

In this order, each as its own step: tracing one booking across all services (OpenTelemetry and Grafana), then Kubernetes with Helm and ArgoCD, then Azure with Terraform. None of them is needed to show the project.
