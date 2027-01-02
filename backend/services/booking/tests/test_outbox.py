"""The outbox relay, driven by hand: what is published, in which order, and what a crash does."""

import pytest
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from trippilot_booking.models import Base, OutboxMessage
from trippilot_booking.outbox import OutboxRelay
from trippilot_common.contracts import AuthorizePayment
from trippilot_common.events import Event


class RecordingBus:
    """Records what is published; can be told to fail on the n-th publish, like a lost broker."""

    def __init__(self, fail_on: int | None = None) -> None:
        self.published: list[Event] = []
        self._fail_on = fail_on

    async def publish(self, topic: str, event: Event) -> None:
        if len(self.published) + 1 == self._fail_on:
            raise ConnectionError("broker unreachable")
        self.published.append(event)


@pytest.fixture
async def sessions(infra: tuple[AsyncEngine, Redis]) -> async_sessionmaker[AsyncSession]:
    engine = infra[0]
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


async def save(sessions: async_sessionmaker[AsyncSession], *booking_ids: str) -> None:
    async with sessions.begin() as session:
        session.add_all(
            OutboxMessage.of(AuthorizePayment(booking_id=b, amount_inr=4400, payment_token="t"))
            for b in booking_ids
        )


async def unpublished(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as session:
        rows = await session.scalars(
            select(OutboxMessage).where(OutboxMessage.published_at.is_(None))
        )
        return len(rows.all())


async def test_messages_are_published_oldest_first_and_marked(sessions) -> None:
    await save(sessions, "b-1", "b-2", "b-3")
    bus = RecordingBus()

    assert await OutboxRelay(sessions).publish_pending(bus) == 3

    assert [event.key for event in bus.published] == ["b-1", "b-2", "b-3"]
    assert await unpublished(sessions) == 0
    assert await OutboxRelay(sessions).publish_pending(bus) == 0


async def test_a_crash_mid_batch_republishes_rather_than_loses(sessions) -> None:
    await save(sessions, "b-1", "b-2")
    crashing = RecordingBus(fail_on=2)

    with pytest.raises(ConnectionError):
        await OutboxRelay(sessions).publish_pending(crashing)
    # b-1 reached the broker, but the transaction marking it published was rolled back.
    assert await unpublished(sessions) == 2

    retry = RecordingBus()
    await OutboxRelay(sessions).publish_pending(retry)

    assert [event.key for event in retry.published] == ["b-1", "b-2"]
    assert await unpublished(sessions) == 0
    # b-1 went out twice with the same event_id, so consumers can recognise the duplicate.
    assert crashing.published[0].event_id == retry.published[0].event_id
