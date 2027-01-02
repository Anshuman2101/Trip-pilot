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


async def test_listeners_each_get_every_event_while_a_group_shares_them(servers: str) -> None:
    # Live-update processes must each see every seat change. Listening, they do; as members of
    # one consumer group, the events are divided between them, so each browser would miss some.
    prefix = f"test-{uuid4().hex[:8]}."
    listened: list[list[tuple[str, str]]] = [[], []]
    grouped: list[list[tuple[str, str]]] = [[], []]
    buses = [KafkaEventBus(servers, topic_prefix=prefix) for _ in range(4)]
    for n in range(2):
        buses[n].listen("seats", _collect(listened[n]))
        buses[2 + n].subscribe("seats", "live-updates", _collect(grouped[n]))
    try:
        for bus in buses:
            await bus.start()
        await _wait_until_both_group_members_receive(grouped, buses[0])
        sent = sorted(f"TP{100 + n}-20270108" for n in range(30))  # 30 flights over 3 partitions
        for key in sent:
            await buses[0].publish("seats", Event(type="SeatsChanged", key=key))

        await _eventually(lambda: _seats(listened[0]) == _seats(listened[1]) == sent)
        await _eventually(lambda: sorted(_seats(grouped[0]) + _seats(grouped[1])) == sent)
        assert 0 < len(_seats(grouped[0])) < 30 and 0 < len(_seats(grouped[1])) < 30
    finally:
        for bus in buses:
            await bus.stop()


async def test_a_listener_starts_from_now_without_replaying_history(servers: str) -> None:
    prefix = f"test-{uuid4().hex[:8]}."
    publisher = KafkaEventBus(servers, topic_prefix=prefix)
    publisher.listen("seats", _collect([]))  # creates the topic
    await publisher.start()
    await publisher.publish("seats", Event(type="SeatsChanged", key="old"))
    late: list[tuple[str, str]] = []
    listener = KafkaEventBus(servers, topic_prefix=prefix)
    listener.listen("seats", _collect(late))
    try:
        await listener.start()
        await publisher.publish("seats", Event(type="SeatsChanged", key="new"))

        await _eventually(lambda: _seats(late) == ["new"])
    finally:
        await listener.stop()
        await publisher.stop()


def _collect(into: list[tuple[str, str]]):
    async def handle(event: Event) -> None:
        into.append((event.type, event.key))

    return handle


def _seats(received: list[tuple[str, str]]) -> list[str]:
    return sorted(key for kind, key in received if kind == "SeatsChanged")


async def _eventually(condition, timeout: float = 60) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.1)


async def _wait_until_both_group_members_receive(grouped, bus: KafkaEventBus) -> None:
    """A new group takes a few seconds to share out its partitions: send probes until it has."""
    probe = 0
    async with asyncio.timeout(60):
        while not (grouped[0] and grouped[1]):
            await bus.publish("seats", Event(type="Probe", key=f"probe-{probe}"))
            probe += 1
            await asyncio.sleep(0.5)
