# Guide 04: Load test with k6 and record the numbers

Run on a machine you control (e.g. a personal laptop), not in CI: shared CI machines give noisy numbers. Prerequisites: [guide 00](00-setup.md), plus k6.

## 1. Install k6

| OS | Command |
|---|---|
| Windows | `winget install k6 --source winget` |
| macOS | `brew install k6` |
| Linux | see https://grafana.com/docs/k6/latest/set-up/install-k6/ |

Check: `k6 version`.

## 2. Start TripPilot with a fresh database

Failure simulation must be off, so every booking can be confirmed.

**Local mode** (works today), from `backend/` with the venv active:

```bash
# Windows PowerShell: Remove-Item -Recurse data; $env:PAYMENT_DECLINE_RATE=0; $env:TICKETING_FAILURE_RATE=0
rm -rf data && export PAYMENT_DECLINE_RATE=0 TICKETING_FAILURE_RATE=0
uvicorn trippilot_monolith.main:create_app --factory --port 8000
```

Local mode keeps everything in one process with SQLite. Its numbers show the code works under contention, but SQLite allows one writer at a time, so **don't put local-mode latency on the resume**.

**Full mode:** `docker compose down -v`, then `docker compose up --build --wait` from the repository root ([guide 01](01-run-full-stack.md)). Use these numbers for the resume.

## 3. Run the flash sale

In a second terminal, also from `backend/`:

```bash
k6 run loadtest/flash-sale.js                                      # 100 buyers/s for 60 s
k6 run -e PEAK_RATE=300 -e DURATION=120s loadtest/flash-sale.js     # heavier
```

| Variable | Default | Meaning |
|---|---|---|
| `BASE_URL` | `http://127.0.0.1:8000` | where the booking API runs |
| `ROUTE`, `DATE` | `BLR-GOI`, tomorrow | the flight being sold (the one with most seats left) |
| `PEAK_RATE` | `100` | buyers arriving per second |
| `DURATION` | `60s` | time at the peak, after a 10 s ramp-up |
| `P99_MS`, `SAGA_P99_MS` | `500`, `3000` | latency limits for the pass/fail |

**Expected:** k6 exits with code 0, and the report at the end shows:

```
| Seats sold (201 responses) | 180 |
| Seats booked in the database | 180 |
| Database agrees with responses | yes |
| Seats sold twice | none |
| Thresholds | all passed |
```

## 4. Read the results

- **Seats sold twice: none** and **Database agrees: yes** are the correctness proof.
- **p99** per step is the number to quote; ignore averages.
- **Buyers the load generator could not start** must be 0. If not, k6 ran out of virtual users: the machine running k6 is the bottleneck, so the numbers are not valid. Lower `PEAK_RATE` or raise `maxVUs` in the script.
- **Booked to confirmed (saga)** shows how far the asynchronous saga lags behind the bookings at that load.

Find the highest `PEAK_RATE` that still passes: double it until a threshold fails, then halve the gap.

## 5. Record the numbers

Write down, together:

- the hardware (CPU, RAM), OS and run mode;
- `PEAK_RATE`, `DURATION`, buyers started, seats sold;
- hold and book p99, saga p99, unexpected errors.

Then fill in the blanks in the resume line, e.g. *"zero double-bookings across N concurrent buyers in a k6 flash-sale test at p99 X ms"*, and update the README.

## Troubleshooting

| Problem | Fix |
|---|---|
| `no BLR-GOI flights on <date>` | The server must be running and seeded; `DATE` must be within 14 days from the server's start date. |
| Many `checks` failures on `saga: confirmed` | Failure simulation is on: set `PAYMENT_DECLINE_RATE=0` and `TICKETING_FAILURE_RATE=0`, then restart. |
| `dropped_iterations` above 0 | The load generator is saturated; see step 4. |
| `Database agrees: NO` | Investigate before anything else. Keep the k6 output and the database for analysis. |
