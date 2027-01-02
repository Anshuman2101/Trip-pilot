"""Live updates for the web app, over server-sent events (SSE).

Every instance listens to every seat and booking event (a broadcast, not a consumer group: each
browser is connected to one instance, and every instance must see every event), and forwards
each one to the browsers watching that flight or booking. It keeps no state: a browser loads the
current seat map or booking from the API when it connects, then applies these events on top.
"""

import asyncio
import json
from collections import defaultdict
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from fastapi import APIRouter, FastAPI
from fastapi.responses import StreamingResponse

from trippilot_common.contracts import (
    BOOKING_EVENTS,
    INVENTORY_EVENTS,
    BookingCancelled,
    BookingConfirmed,
    SeatsChanged,
    parse,
)
from trippilot_common.events import Event, EventBus

KEEP_ALIVE = 15.0  # seconds of silence before a comment line, so proxies keep the stream open
QUEUE_SIZE = 100  # events waiting for one browser; a browser this far behind is disconnected
RETRY_MS = 3000  # how long a browser waits before reconnecting


@dataclass(frozen=True)
class Update:
    event: str  # the SSE event name
    data: dict


_CLOSE = Update("close", {})


class Hub:
    """Browsers watching a channel (a flight or a booking), each with a bounded queue."""

    def __init__(self, queue_size: int = QUEUE_SIZE) -> None:
        self._watchers: defaultdict[str, set[asyncio.Queue[Update]]] = defaultdict(set)
        self._queue_size = queue_size

    @contextmanager
    def watch(self, channel: str) -> Iterator[asyncio.Queue[Update]]:
        queue: asyncio.Queue[Update] = asyncio.Queue(self._queue_size)
        self._watchers[channel].add(queue)
        try:
            yield queue
        finally:
            self._watchers[channel].discard(queue)
            if not self._watchers[channel]:
                del self._watchers[channel]

    def send(self, channel: str, update: Update) -> None:
        for queue in list(self._watchers.get(channel, ())):
            try:
                queue.put_nowait(update)
            except asyncio.QueueFull:
                # Too slow to keep up: close its stream. It reconnects and reloads the snapshot,
                # instead of this process holding an ever-growing backlog for it.
                queue.get_nowait()
                queue.put_nowait(_CLOSE)

    def watchers(self, channel: str) -> int:
        return len(self._watchers.get(channel, ()))


class LiveModule:
    name = "live"

    def __init__(self, *, keep_alive: float = KEEP_ALIVE, queue_size: int = QUEUE_SIZE) -> None:
        self.hub = Hub(queue_size)
        self._keep_alive = keep_alive

    def register(self, app: FastAPI, bus: EventBus) -> None:
        bus.listen(INVENTORY_EVENTS, self.handle)
        bus.listen(BOOKING_EVENTS, self.handle)
        app.include_router(self._router())

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def handle(self, event: Event) -> None:
        """Forward an event to the browsers watching its flight or booking."""
        match parse(event):
            case SeatsChanged() as change:
                data = change.model_dump(mode="json", exclude={"flight_id"})
                self.hub.send(f"flight:{change.flight_id}", Update("seats", data))
            case BookingConfirmed(booking_id=booking_id, ticket_no=ticket_no):
                data = {"status": "CONFIRMED", "ticket_no": ticket_no}
                self.hub.send(f"booking:{booking_id}", Update("booking", data))
            case BookingCancelled(booking_id=booking_id, reason=reason):
                data = {"status": "CANCELLED", "cancel_reason": reason}
                self.hub.send(f"booking:{booking_id}", Update("booking", data))

    def _router(self) -> APIRouter:
        router = APIRouter(tags=["live updates"])

        @router.get("/live/flights/{flight_id}", response_class=StreamingResponse)
        async def flight_updates(flight_id: str) -> StreamingResponse:
            """Seat changes on one flight as they happen (server-sent events): `event: seats`
            with the seats, their new status (held, booked or free) and, for held seats, when
            the hold ends."""
            return self._stream(f"flight:{flight_id}")

        @router.get("/live/bookings/{booking_id}", response_class=StreamingResponse)
        async def booking_updates(booking_id: str) -> StreamingResponse:
            """The booking's outcome when the saga finishes (server-sent events):
            `event: booking` with CONFIRMED and the ticket number, or CANCELLED and why."""
            return self._stream(f"booking:{booking_id}")

        return router

    def _stream(self, channel: str) -> StreamingResponse:
        return StreamingResponse(
            self.events(channel),
            media_type="text/event-stream",
            # No caching, and no buffering in a proxy such as nginx: each event goes out at once.
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    async def events(self, channel: str) -> AsyncIterator[str]:
        """The SSE text for one browser: updates as they come, a comment after each quiet spell."""
        with self.hub.watch(channel) as queue:
            yield f"retry: {RETRY_MS}\n: watching {channel}\n\n"
            while True:
                try:
                    update = await asyncio.wait_for(queue.get(), self._keep_alive)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if update is _CLOSE:
                    return
                yield f"event: {update.event}\ndata: {json.dumps(update.data)}\n\n"
