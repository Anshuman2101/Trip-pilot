"""Full-mode EventBus on Kafka.

At-least-once: an offset is committed only after its handler finished (or the event was
dead-lettered), so after a crash the event is delivered again. Handlers must be idempotent.
"""

import asyncio
import logging
from collections.abc import Sequence

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient, NewTopic

from trippilot_common.adapters.delivery import (
    RETRY_DELAYS,
    at_most_once,
    dead_letter_topic,
    deliver,
)
from trippilot_common.events import Event, Handler

logger = logging.getLogger(__name__)


class KafkaEventBus:
    """One consumer per group, reading all of that group's topics."""

    def __init__(
        self,
        bootstrap_servers: str,
        *,
        topic_prefix: str = "",
        partitions: int = 3,
        retry_delays: Sequence[float] = RETRY_DELAYS,
    ) -> None:
        self._servers = bootstrap_servers
        self._prefix = topic_prefix
        self._partitions = partitions
        self._retry_delays = retry_delays
        self._handlers: dict[str, dict[str, Handler]] = {}  # group -> topic -> handler
        self._listeners: dict[str, list[Handler]] = {}  # topic -> handlers
        self._producer: AIOKafkaProducer | None = None
        self._consumers: list[AIOKafkaConsumer] = []
        self._tasks: list[asyncio.Task[None]] = []

    def subscribe(self, topic: str, group: str, handler: Handler) -> None:
        if self._producer is not None:
            raise RuntimeError("subscribe before start(): consumers are created at start")
        handlers = self._handlers.setdefault(group, {})
        if topic in handlers:
            raise ValueError(f"group {group!r} is already subscribed to topic {topic!r}")
        handlers[topic] = handler

    def listen(self, topic: str, handler: Handler) -> None:
        if self._producer is not None:
            raise RuntimeError("listen before start(): consumers are created at start")
        self._listeners.setdefault(topic, []).append(at_most_once(handler))

    async def publish(self, topic: str, event: Event) -> None:
        if self._producer is None:
            raise RuntimeError("the Kafka bus is not started")
        await self._producer.send_and_wait(
            self._prefix + topic, key=event.key.encode(), value=event.model_dump_json().encode()
        )

    async def start(self) -> None:
        if self._producer is not None:
            return
        topics = {topic for handlers in self._handlers.values() for topic in handlers}
        await self._create_topics(
            topics | {dead_letter_topic(t) for t in topics} | set(self._listeners)
        )
        # Idempotent producer: a retried send can't be written twice or overtake a later one.
        producer = AIOKafkaProducer(
            bootstrap_servers=self._servers, enable_idempotence=True, acks="all"
        )
        await producer.start()
        self._producer = producer
        for group, handlers in self._handlers.items():
            consumer = AIOKafkaConsumer(
                *(self._prefix + topic for topic in handlers),
                bootstrap_servers=self._servers,
                group_id=self._prefix + group,
                enable_auto_commit=False,
                auto_offset_reset="earliest",
            )
            await consumer.start()
            self._consumers.append(consumer)
            self._tasks.append(
                asyncio.create_task(self._consume(consumer, handlers), name=f"kafka:{group}")
            )
        if self._listeners:
            # No group: this consumer gets every partition, from the newest message on, and
            # commits nothing. Every process listening gets every event: a broadcast.
            listener = AIOKafkaConsumer(
                *(self._prefix + topic for topic in self._listeners),
                bootstrap_servers=self._servers,
                group_id=None,
                enable_auto_commit=False,
                auto_offset_reset="latest",
            )
            await listener.start()
            await _pin_to_end(listener)
            self._consumers.append(listener)
            self._tasks.append(asyncio.create_task(self._listen(listener), name="kafka:listen"))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for consumer in self._consumers:
            await consumer.stop()
        if self._producer is not None:
            await self._producer.stop()
        self._tasks, self._consumers, self._producer = [], [], None

    async def _consume(self, consumer: AIOKafkaConsumer, handlers: dict[str, Handler]) -> None:
        async for record in consumer:
            topic = record.topic.removeprefix(self._prefix)
            partition = TopicPartition(record.topic, record.partition)
            try:
                event = Event.model_validate_json(record.value)
                if not await deliver(event, handlers[topic], self._retry_delays):
                    await self.publish(dead_letter_topic(topic), event)
                await consumer.commit({partition: record.offset + 1})
            except Exception:
                logger.exception("could not finish %s@%d; reading it again", topic, record.offset)
                consumer.seek(partition, record.offset)
                await asyncio.sleep(1)

    async def _listen(self, consumer: AIOKafkaConsumer) -> None:
        async for record in consumer:
            try:
                event = Event.model_validate_json(record.value)
            except ValueError:
                logger.warning("skipped an unreadable event on %s", record.topic)
                continue
            for handler in self._listeners[record.topic.removeprefix(self._prefix)]:
                await handler(event)

    async def _create_topics(self, topics: set[str]) -> None:
        admin = AIOKafkaAdminClient(bootstrap_servers=self._servers)
        await admin.start()
        try:
            missing = {self._prefix + topic for topic in topics} - set(await admin.list_topics())
            if missing:
                # Replication factor 1 suits a single broker; production topics use 3.
                await admin.create_topics(
                    [NewTopic(name, self._partitions, 1) for name in sorted(missing)]
                )
        finally:
            await admin.close()


async def _pin_to_end(consumer: AIOKafkaConsumer, timeout: float = 30) -> None:
    """Fix each partition's position now, so "from now on" starts when start() returns."""
    async with asyncio.timeout(timeout):
        while not consumer.assignment():
            await asyncio.sleep(0.05)
        for partition in consumer.assignment():
            await consumer.position(partition)
