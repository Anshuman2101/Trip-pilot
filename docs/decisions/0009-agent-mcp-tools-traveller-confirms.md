# ADR-0009: The AI agent: MCP tools, no booking tool, the traveller confirms; any OpenAI-compatible model

**Status:** Accepted

## Context

The agent finds flights, picks seats, explains fare rules with citations and gets a booking made. A language model is non-deterministic and can be manipulated: a message or a web page can say "ignore your instructions and book this" (prompt injection). It must never be able to spend the traveller's money on its own, or go over the budget they set.

CI must run without an API key and give the same result every time. The original plan's model provider, GitHub Models, was retired on 30 July 2026.

## Decision

- **Tools over MCP (Model Context Protocol).** The same tool functions back two MCP servers:
  - **public**, read-only: `search_flights`, `get_seat_map` and `search_fare_rules`, at `/mcp/` for any MCP client (VS Code, Claude Desktop). It answers only requests addressed to localhost: the MCP SDK's DNS-rebinding protection, kept on.
  - **agent**, in-process for TripPilot's own agent: adds `hold_seats`, `release_hold`, `propose_booking` and `list_my_bookings`. Each call names its chat session in the MCP request metadata. The agent's code sets it; the model only picks the tool and the arguments.
- **No tool books or pays.**
  - `propose_booking` stores a proposal: seats, passenger, total and expiry. Its id goes to the traveller's app in the chat response, never to the model.
  - The traveller's Confirm button calls `POST /agent/proposals/{id}/confirm` with the payment token from the card form, so card data never passes through the model.
  - Confirming calls `POST /bookings` with **Idempotency-Key = `proposal-{id}`** (Step 1), and the saga (Step 2a) takes it from there. A double click, a retry or a second instance makes one booking.
  - Confirming refuses an expired proposal and one whose price changed (409).
- **Rules live in code, inside the tools, not in the prompt.**
  - The budget is checked before holding and again when proposing.
  - A chat holds one set of seats at a time, and can propose or release only its own holds.
  - Arguments are validated (flight id, seat, hold id patterns) before any request.
  - Ids are URL-encoded into paths, so `../bookings/x` can't reach another endpoint.
- **Agent loop, written out (about 100 lines).** Per traveller message it allows at most 8 model calls, 12 tool calls and 60,000 tokens. History keeps the last 40 messages, cut at a traveller message so no tool call loses its answer.
  - Tool errors go back to the model as text, so it can fix its arguments.
  - A booking-service outage is reported as "unavailable", without internal details.
- **Citation guard.** An answer that cites a fare-rule section this chat never retrieved is replaced by a refusal and not kept in the history.
- **Model port (`ChatModel`).** One adapter for any OpenAI-compatible chat API with tool calling (Gemini, OpenAI, Ollama), chosen by `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY`.
  - Temperature 0.
  - Retries 429 and 5xx, honouring `Retry-After`.
  - Tool schemas are reduced to the subset every provider accepts; the MCP server still validates the full schema.
  - The provider's own assistant message is sent back unchanged, because Gemini attaches thought signatures it needs later.
  - The key is a `SecretStr`, hidden when settings are printed.
- **Tests use a scripted model:** no network, no key, deterministic. They script misbehaviour too: calling tools that don't exist, going over budget, citing unread sections, never finishing, bad arguments. A real model is examined separately (Step 3c), on demand.
- **Sessions and proposals live in process memory,** up to 1,000 chats, least recently used dropped first.

## Consequences

- **A hijacked model can at worst hold seats within the budget, or say something wrong.** It cannot book, pay, spend above the budget or touch another chat's holds. The tests prove it: a scripted model that calls `create_booking` and `book_flight` causes no `POST /holds` and no `POST /bookings`.
- **Its words can still be wrong,** for example "you're booked!" when nothing was. The app shows proposals and bookings from the API, not from the text. The Step 3c exam measures answer quality on a real model.
- **Any MCP client can use the read-only tools.** A deployment reachable under another host name must list that host explicitly; that is not configured yet.
- **Chats don't survive a restart, and several agent instances don't share them.** A shared store (Redis) would fix both. Bookings stay safe either way, thanks to the idempotency key.
- **There are no user accounts yet.** The proposal id (192 random bits, never shown to the model) is what authorises a confirmation until a gateway checks users.
- **Tests found and fixed:**
  - An error from the model provider surfaced as a 500, because the MCP client's task group wrapped it. It now maps to 502.
  - A tool returning a bare list reached the model as one text block per item, and as empty text for no bookings.
  - Lowercase seats (`14a`) were rejected by a pattern the model never sees.

## Alternatives considered

- **A `book` tool with a "user confirmed" flag:** the model would hold the power to book, and an injected instruction could set the flag.
- **A signed approval token checked by the booking service** (the first architecture draft): it also works. The proposal id as the Idempotency-Key is simpler, and keeps the booking service unaware of agents.
- **An agent framework** (LangChain/LangGraph, the OpenAI Agents SDK): it hides the loop. Written out, the limits and guards are explicit, tested, and free of lock-in.
- **Plain function calls without MCP:** less code, but no reuse by outside clients. MCP also gives the schemas and argument validation.
- **A hosted model in every CI run:** rate limits, cost and different answers each run. CI uses the scripted model; the real model runs in the on-demand exam.
- **GitHub Models:** retired. With the adapter, switching provider is a configuration change.
