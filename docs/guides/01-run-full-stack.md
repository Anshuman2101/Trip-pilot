# Guide 01: Run the full stack with Docker Compose

Starts full mode on one machine: five services, Kafka, PostgreSQL, Redis and nginx. Needs Docker with Compose 2.24 or newer (`docker compose version`) and [guide 00](00-setup.md), steps 1 and 2. Python and Node aren't needed: the images are built inside Docker.

CI runs these steps on Linux on every push. If something differs on Windows or macOS, check the troubleshooting table first.

## 1. Add a model for the chat (optional)

Create `backend/.env` from `backend/.env.example` and fill in the `LLM_*` lines. Without it the chat answers 503 and everything else works. Every line must be `NAME=value`, a comment starting with `#`, or empty.

For Ollama on the same machine, use `LLM_BASE_URL=http://host.docker.internal:11434/v1`: inside a container, `localhost` is the container itself.

## 2. Start it

From the repository root:

```bash
docker compose up --build --wait
```

The first build downloads the base images, the packages and the embedding model. `--wait` returns when every container is healthy.

**Expected:** `docker compose ps` lists 9 containers, all running, and those with a health check `(healthy)`.

Open http://localhost:8000 for the web app, or http://localhost:8000/docs for the booking API. To use another port, set `PORT` (PowerShell: `$env:PORT = "8080"`).

## 3. Check it

With any Python 3.12 (no packages needed):

```bash
python backend/tests/stack/smoke.py
```

**Expected:** six lines starting with `ok:`.

## 4. Look inside

```bash
docker compose logs -f booking payment ticketing          # watch a saga pass through the services
docker compose exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list
docker compose exec postgres psql -U trippilot -d booking -c "select booking_id, status, ticket_no from bookings;"
```

## 5. Break it

Stop payment, book a seat in the web app, and watch it stay on "Confirming". Then start payment again:

```bash
docker compose stop payment
docker compose start payment
```

To run all four drills (payment down, Kafka down, a live copy killed, everything restarted):

```bash
docker compose up --wait --scale live=2
python backend/tests/stack/drills.py
```

## 6. Stop it

```bash
docker compose down        # bookings and Kafka's messages are kept
docker compose down -v     # deletes them too: a fresh start
```

## Troubleshooting

| Problem | Fix |
|---|---|
| `failed to read backend/.env` or `unexpected character` | A line is neither `NAME=value` nor a comment. Often a comment lost its `#`. |
| `port is already allocated` on 8000 | Local mode or another program uses it. Stop it, or set `PORT`. |
| A certificate error during `npm ci` or `pip install` | A company proxy intercepts HTTPS. Build on a network without one. |
| `database "booking" does not exist` | The databases are created only on an empty volume: `docker compose down -v`, then start again. |
| A container is `unhealthy` | `docker compose logs <service>`. Kafka needs memory: give Docker at least 4 GB. |
| The chat answers 503 | No model is configured: step 1, then `docker compose up --wait` again. |
