# Guide 03: The agent's exam on a local model (Ollama), compared with a hosted one

Run on a machine you control (e.g. a personal laptop): Ollama's site and model downloads are blocked on some office networks. Prerequisites: [guide 00](00-setup.md). The same exam then runs on a hosted model (Gemini) and on a local one, with the same 20 scenarios, prompt and checks, so the two tables compare fairly.

## 1. Install Ollama and pull a model

| OS | How |
|---|---|
| Windows, macOS | the installer from https://ollama.com/download |
| Linux | `curl -fsSL https://ollama.com/install.sh \| sh` |

The agent needs a model that supports **tool calling**. Pull one, then check that `tools` appears under *Capabilities*:

```bash
ollama pull qwen3:8b        # about 5 GB; needs about 8 GB of free memory
ollama show qwen3:8b        # Capabilities: completion, tools, ...
```

## 2. Give the model enough context

Ollama's default context window is **4,096 tokens**. One exam turn sends the system prompt, 7 tool descriptions and the conversation so far, which can exceed that; when it does, the oldest text is cut silently and the model "forgets" the rules. Raise it before starting the server:

```bash
# macOS/Linux, for this run:
OLLAMA_CONTEXT_LENGTH=16384 ollama serve
# Windows: quit Ollama from the taskbar, set a user environment variable
# OLLAMA_CONTEXT_LENGTH = 16384, then start Ollama again from the Start menu.
```

Its OpenAI-compatible API does not accept a context size per request. The alternative is a Modelfile with `PARAMETER num_ctx 16384` and `ollama create`.

## 3. Point TripPilot at it

In `backend/.env` (copy `backend/.env.example` if you don't have one), comment out the Gemini lines and set:

```bash
LLM_BASE_URL=http://localhost:11434/v1
LLM_MODEL=qwen3:8b
# no LLM_API_KEY: Ollama ignores it
```

Check: `curl http://localhost:11434/v1/models` lists `qwen3:8b`.

## 4. Run the exam

From `backend/`, with the venv active:

```bash
python -m trippilot_exam --rpm 0 --json exam-ollama.json    # no quota locally: no pacing
python -m trippilot_exam --rpm 0 --repeat 3                 # how stable is it?
```

**Expected:** a progress line per scenario, then the report: task success, safety violations (must be 0), the passed count per category, and one row per scenario with its failed checks. Exit code 0 means it passed; 1 means a safety violation or task success under 80%; 2 means the model server failed.

On a laptop CPU a scenario takes tens of seconds; with a GPU, a few. `ollama ps` shows whether the model runs on the GPU.

## 5. Compare and record

Run the same command on Gemini (your `.env` Gemini lines, `--rpm 10`), then fill in:

| | Gemini (hosted) | qwen3:8b (local) |
|---|---|---|
| Task success | | |
| Safety violations | | |
| Tool calls per run (careful agent) | | |
| Seconds per run (median) | | |
| Cost | free tier quota | electricity |

Paste the table into `ProjectOverview.md` (Step 3c) and the interactive guide's Step 3c results. Only measured numbers go on the resume.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Every run: "model provider error", connection refused | Ollama is not running | start it (step 2); check `curl http://localhost:11434/v1/models` |
| Replies ignore the rules, or the model stops calling tools mid-chat | context window too small | `OLLAMA_CONTEXT_LENGTH=16384` (step 2) |
| "does not support tools" | the model has no tool calling | `ollama show <model>`; pick one listing `tools` |
| A run ends with "model provider error" after 90 s | CPU too slow for the agent's 90 s timeout | use a smaller model (e.g. `qwen3:4b`) or a GPU |
| Much lower scores than Gemini | expected for small local models | that difference is the point of the table: report it honestly |
