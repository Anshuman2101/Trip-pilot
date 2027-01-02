"""Kafka-only behaviour, against a real broker (needs TEST_KAFKA_BOOTSTRAP_SERVERS, as in CI)."""

import asyncio
import os
from uuid import uuid4

import pytest

from trippilot_common.adapters.kafka_bus import KafkaEventBus
from trippilot_common.events import Event

pytestmark = pytest.mark.integration


@pytest.fixture
def servers() -> str:
    servers = os.getenv("TEST_KAFKA_BOOTSTRAP_SERVERS")
    if not servers:
        pytest.skip("set TEST_KAFKA_BOOTSTRAP_SERVERS to run against real Kafka")
    return servers


async def test_an_event_is_delivered_again_if_its_consumer_dies_before_finishing(
    servers: str,
) -> None:
    prefix = f"test-{uuid4().hex[:8]}."
    started = asyncio.Event()
    received_again: asyncio.Future[Event] = asyncio.get_running_loop().create_future()

    async def dies_midway(event: Event) -> None:
        started.set()
        await asyncio.Event().wait()  # never finishes: the process "crashes" here

    async def finishes(event: Event) -> None:
        received_again.set_result(event)

    crashing = KafkaEventBus(servers, topic_prefix=prefix)
    crashing.subscribe("payments", "payment", dies_midway)
    await crashing.start()
    sent = Event(type="AuthorizePayment", key="booking-1")
    await crashing.publish("payments", sent)
    await asyncio.wait_for(started.wait(), timeout=30)
    await crashing.stop()  # its offset was never committed

    replacement = KafkaEventBus(servers, topic_prefix=prefix)
    replacement.subscribe("payments", "payment", finishes)
    await replacement.start()
    try:
        assert (await asyncio.wait_for(received_again, timeout=60)).event_id == sent.event_id
    finally:
        await replacement.stop()
