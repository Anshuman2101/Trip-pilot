"""Transactional outbox relay: publishes saved messages in order, then marks them published.

At-least-once: if the process dies between publishing and marking, the message is sent again.
"""

import asyncio
import logging
from contextlib import suppress
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trippilot_booking.models import OutboxMessage
from trippilot_common.events import EventBus

logger = logging.getLogger(__name__)


class OutboxRelay:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        interval: float = 1.0,
        batch_size: int = 100,
    ) -> None:
        self._sessions = sessions
        self._interval = interval
        self._batch_size = batch_size
        self._wakeup = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def notify(self) -> None:
        """Call after committing outbox rows, to publish them now instead of at the next poll."""
        self._wakeup.set()

    def start(self, bus: EventBus) -> None:
        self._task = asyncio.create_task(self._run(bus), name="outbox-relay")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def publish_pending(self, bus: EventBus) -> int:
        """Publish one batch of unpublished messages, oldest first. Returns how many."""
        async with self._sessions.begin() as session:
            rows = (
                await session.scalars(
                    select(OutboxMessage)
                    .where(OutboxMessage.published_at.is_(None))
                    .order_by(OutboxMessage.id)
                    .limit(self._batch_size)
                    # With several booking instances, each row is picked by only one relay.
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for row in rows:
                await bus.publish(row.topic, row.to_event())
                row.published_at = datetime.now(UTC)
        return len(rows)

    async def _run(self, bus: EventBus) -> None:
        while True:
            with suppress(TimeoutError):
                await asyncio.wait_for(self._wakeup.wait(), self._interval)
            self._wakeup.clear()
            try:
                while await self.publish_pending(bus) == self._batch_size:
                    pass
            except Exception:
                logger.exception("outbox relay failed; retrying in %s s", self._interval)
