"""Event model and the EventBus port that every service depends on."""

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field


class Event(BaseModel):
    """Something that already happened, e.g. ``BookingCreated``. Immutable once created."""

    model_config = ConfigDict(frozen=True)

    type: str
    # Events with the same key are delivered in order (the Kafka partition key).
    key: str
    payload: dict[str, Any] = Field(default_factory=dict)
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


Handler = Callable[[Event], Awaitable[None]]


class EventBus(Protocol):
    """Publish/subscribe port. Local mode: in-memory queues. Full mode: Kafka."""

    async def publish(self, topic: str, event: Event) -> None: ...

    def subscribe(self, topic: str, group: str, handler: Handler) -> None:
        """Every ``group`` receives every event on ``topic``, like a Kafka consumer group."""
        ...

    def listen(self, topic: str, handler: Handler) -> None:
        """This process receives every event published on ``topic`` from now on, whoever else
        listens (a broadcast, for live updates). Nothing is replayed, retried or dead-lettered."""
        ...

    async def start(self) -> None: ...

    async def stop(self) -> None: ...
