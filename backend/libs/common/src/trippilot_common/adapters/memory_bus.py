"""Local-mode EventBus: in-process asyncio queues, no broker needed."""

import asyncio
from collections.abc import Sequence
from uuid import uuid4

from trippilot_common.adapters.delivery import (
    RETRY_DELAYS,
    at_most_once,
    dead_letter_topic,
    deliver,
)
from trippilot_common.events import Event, Handler


class InMemoryEventBus:
    """One queue and one worker per (topic, group), mirroring a Kafka consumer group.

    Unlike Kafka, events are not retained: anything published before a group subscribes is lost.
    """

    def __init__(self, retry_delays: Sequence[float] = RETRY_DELAYS) -> None:
        self._retry_delays = retry_delays
        self._queues: dict[str, dict[str, asyncio.Queue[Event]]] = {}
        self._handlers: dict[tuple[str, str], Handler] = {}
        self._workers: list[asyncio.Task[None]] = []
        self._pending = 0
        self._idle = asyncio.Event()
        self._idle.set()
        self._running = False

    def subscribe(self, topic: str, group: str, handler: Handler) -> None:
        groups = self._queues.setdefault(topic, {})
        if group in groups:
            raise ValueError(f"group {group!r} is already subscribed to topic {topic!r}")
        groups[group] = asyncio.Queue()
        self._handlers[(topic, group)] = handler
        if self._running:
            self._spawn_worker(topic, group)

    def listen(self, topic: str, handler: Handler) -> None:
        # A group of its own: it gets every event, like a Kafka consumer without a group.
        self.subscribe(topic, f"listener-{uuid4().hex}", at_most_once(handler))

    async def publish(self, topic: str, event: Event) -> None:
        for queue in self._queues.get(topic, {}).values():
            self._pending += 1
            self._idle.clear()
            queue.put_nowait(event)

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        for topic, groups in self._queues.items():
            for group in groups:
                self._spawn_worker(topic, group)

    async def stop(self) -> None:
        self._running = False
        for worker in self._workers:
            worker.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    async def wait_until_idle(self) -> None:
        """Wait until every published event, including ones published by handlers, is handled."""
        await self._idle.wait()

    def _spawn_worker(self, topic: str, group: str) -> None:
        worker = asyncio.create_task(self._consume(topic, group), name=f"bus:{topic}:{group}")
        self._workers.append(worker)

    async def _consume(self, topic: str, group: str) -> None:
        queue = self._queues[topic][group]
        handler = self._handlers[(topic, group)]
        while True:
            event = await queue.get()
            try:
                if not await deliver(event, handler, self._retry_delays):
                    await self.publish(dead_letter_topic(topic), event)
            finally:
                queue.task_done()
                self._pending -= 1
                if self._pending == 0:
                    self._idle.set()
