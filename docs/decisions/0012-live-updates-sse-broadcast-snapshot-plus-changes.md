# ADR-0012: Live updates over server-sent events: broadcast listeners, snapshot plus changes

**Status:** Accepted

## Context

Step 4a adds a web app, and three things in it change without the traveller doing anything:

- other travellers hold and book seats on the seat map being looked at;
- a booking's outcome (confirmed or cancelled) arrives seconds after the `201`, when the saga finishes;
- the agent works for several seconds per message, one tool call after another.

The page must show each change as it happens. Polling would cost a request per open page every second, mostly answered "nothing changed", and still lag. In full mode several copies of each service run, and a browser is connected to one of them.

## Decision

- **Server-sent events (SSE).** A browser opens one long HTTP response per thing it watches: `GET /live/flights/{id}` or `GET /live/bookings/{id}` (`text/event-stream`, server to browser only). The browser's `EventSource` reconnects by itself, after the 3 s the stream asks for (`retry: 3000`). After 15 s of silence, the server sends a comment line, so proxies don't close a quiet stream. `Cache-Control: no-cache` and `X-Accel-Buffering: no` stop proxies from caching or buffering the stream.
- **A `live` service** forwards two kinds of events to the browsers watching them:
  - seat changes, on a new topic `inventory.events` (`SeatsChanged`: seats, `held`/`booked`/`free`, and when a hold ends), keyed by flight;
  - booking outcomes, from `booking.events`.

  It keeps no state.
- **A broadcast, not a consumer group.** A consumer group shares the work: each event reaches one member of the group. But every copy of `live` has browsers that need every event. So the event bus gets a second way to subscribe, `listen()`: every process reads every event, from now on, and commits nothing.
  - In Kafka, that is a consumer with no group, pinned to the end of each partition.
  - In memory, it is a private subscription.

  There is no replay, no retry and no dead letter: the next snapshot corrects a missed live update.
- **Snapshot plus changes.** The browser opens the stream first, then loads the snapshot (`GET /flights/{id}/seats` or `GET /bookings/{id}`). Changes that arrive in the meantime wait, then apply on top, in order. After every reconnection it loads the snapshot again, because events missed while disconnected are not replayed.
- **Holds expire in the browser.** A Redis hold ends silently, when its keys expire, so no event announces it. Each `held` event and each held seat in the seat map carries when the hold ends. After that time, the browser shows the seat as free. There are no keyspace notifications and no expiry scanner.
- **Only some changes are guaranteed.**
  - Holds and releases are announced best-effort: published in the background with a 5 s timeout, so a slow bus never slows or fails a hold.
  - "Booked" seats and the seats a cancellation frees go through the outbox, in the same transaction as the change (Step 2a), so they can't be lost.
- **Slow browsers are disconnected.** Each browser gets a queue of at most 100 events. When it is full, that browser's stream is closed; it reconnects and reloads the snapshot. One slow client can't make the server's memory grow.
- **The agent streams its steps in the chat response.** `POST /agent/chat/stream` answers with SSE:
  - first `session`;
  - then a `step` after each tool call;
  - last `reply` (the same body as `/agent/chat`) or `error`.

  `EventSource` can only send GET requests, so the browser reads the POST response with `fetch` and a small SSE parser. If the browser leaves, the chat still finishes on the server and stays in the session.
- **One Idempotency-Key per action, kept until an answer arrives.** The browser creates a key when the traveller holds or books. It keeps the key after a network error or a 5xx, so pressing the button again replays the same action. After any other answer, the next press is a new action with a new key.
- **Finished streams close.** A booking's stream closes once the booking is confirmed or cancelled, and the seat map's closes when the traveller leaves it. Over HTTP/1.1, a browser allows only 6 connections per site, shared by all its tabs.

## Consequences

- **Measured in a browser** on local mode (2 January 2027):
  - A second tab saw seat 5A go free, held, booked, then free again (a declined card), without reloading.
  - The agent's 5 tool steps appeared at +1.4 s, +2.3 s, +2.4 s, +3.3 s and +4.1 s, and its reply at +5.0 s (Gemini 3.5 Flash-Lite). Without streaming, the chat would be blank for 5 s.
  - After a server restart the page reconnected by itself. Its new snapshot showed the seats whose holds the restart had wiped as free.
  - A lost booking response, retried, returned the same booking (`Idempotent-Replayed: true`).
- The browser's clock decides when a held seat looks free. A wrong clock shows it early or late, but Redis still checks every hold, so nothing is double-booked.
- Right after a reconnection, a seat can briefly show an older state: an old change that arrives after a newer snapshot is applied on top of it. The next change or reconnection corrects it. Per-flight version numbers would remove this; not needed yet.
- The live streams aren't authenticated yet. Anyone who knows a booking id (a random UUID) can watch its status. Login comes with the planned gateway.
- Over HTTP/1.1 every stream holds one of the browser's 6 connections per site. Over HTTP/2, behind a proxy, streams share one connection.

## Alternatives considered

- **Polling every second:** simple, but the load grows with every open page, updates lag by up to a second, and most answers say "nothing changed".
- **WebSockets:** two-way, which TripPilot doesn't need, because the browser's own actions are ordinary requests. They are more work to run (the protocol upgrade, custom heartbeats and reconnection), and some proxies block them.
- **Long polling:** fewer wasted requests than polling, but a new request after every event, and the client has to keep events in order across requests.
- **One consumer group for all copies of `live`** (the checkpoint's wrong answer): each event would reach one copy, and browsers connected to the others would miss it.
- **Redis keyspace notifications for expiry:** they are fire-and-forget (lost if nobody is listening at that moment), expired keys can be removed late, and they need server configuration.
- **Replaying missed events on reconnection** (`Last-Event-ID`): needs a per-flight event log kept for a while. The snapshot does the same job with what already exists.
