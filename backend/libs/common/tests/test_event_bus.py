"""Behaviour every EventBus adapter must share. Runs on the in-memory bus, and on real Kafka when
TEST_KAFKA_BOOTSTRAP_SERVERS is set (as in CI)."""

import asyncio
import os
import time
from collections.abc import AsyncIterator, Callable
from uuid import uuid4

import pytest

from trippilot_common.adapters.delivery import dead_letter_topic
from trippilot_common.adapters.kafka_bus import KafkaEventBus
from trippilot_common.adapters.memory_bus import InMemoryEventBus
from trippilot_common.events import Event, EventBus, Handler

MakeBus = Callable[[], EventBus]


@pytest.fixture(params=["memory", pytest.param("kafka", marks=pytest.mark.integration)])
async def make_bus(request: pytest.FixtureRequest) -> AsyncIterator[MakeBus]:
    servers = os.getenv("TEST_KAFKA_BOOTSTRAP_SERVERS")
    if request.param == "kafka" and not servers:
        pytest.skip("set TEST_KAFKA_BOOTSTRAP_SERVERS to run against real Kafka")
    prefix = f"test-{uuid4().hex[:8]}."  # fresh topics and consumer groups for every test
    buses: list[EventBus] = []

    def make() -> EventBus:
        if request.param == "memory":
            bus: EventBus = InMemoryEventBus(retry_delays=(0, 0))
        else:
            bus = KafkaEventBus(servers or "", topic_prefix=prefix, retry_delays=(0, 0))
        buses.append(bus)
        return bus

    yield make
    for bus in buses:
        await bus.stop()


def make_event(n: int, key: str = "booking-1") -> Event:
    return Event(type="TestEvent", key=key, payload={"n": n})


def recorder(into: list[int]) -> Handler:
    async def handle(event: Event) -> None:
        into.append(event.payload["n"])

    return handle


async def eventually(condition: Callable[[], bool], timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.05)


async def test_every_consumer_group_receives_every_event(make_bus: MakeBus) -> None:
    bus = make_bus()
    payments: list[int] = []
    notifications: list[int] = []
    bus.subscribe("bookings", "payment", recorder(payments))
    bus.subscribe("bookings", "notifications", recorder(notifications))
    await bus.start()

    await bus.publish("bookings", make_event(1))

    await eventually(lambda: payments == [1] and notifications == [1])


async def test_every_listener_receives_every_event_in_order(make_bus: MakeBus) -> None:
    bus = make_bus()
    first: list[int] = []
    second: list[int] = []
    bus.listen("seats", recorder(first))
    bus.listen("seats", recorder(second))
    await bus.start()

    for n in range(5):
        await bus.publish("seats", make_event(n, key="TP105-20270108"))

    await eventually(lambda: first == second == [0, 1, 2, 3, 4])


async def test_a_failing_listener_drops_the_event_and_keeps_listening(make_bus: MakeBus) -> None:
    bus = make_bus()
    seen: list[int] = []

    async def fails_on_one(event: Event) -> None:
        if event.payload["n"] == 1:
            raise ValueError("a browser went away")
        seen.append(event.payload["n"])

    bus.listen("seats", fails_on_one)
    await bus.start()

    for n in range(3):
        await bus.publish("seats", make_event(n))

    await eventually(lambda: seen == [0, 2])


async def test_events_with_the_same_key_arrive_in_order(make_bus: MakeBus) -> None:
    bus = make_bus()
    seen: list[int] = []
    bus.subscribe("bookings", "payment", recorder(seen))
    await bus.start()

    for n in range(20):
        await bus.publish("bookings", make_event(n))

    await eventually(lambda: len(seen) == 20)
    assert seen == list(range(20))


async def test_a_handler_that_fails_once_is_retried(make_bus: MakeBus) -> None:
    bus = make_bus()
    attempts: list[int] = []

    async def flaky(event: Event) -> None:
        attempts.append(event.payload["n"])
        if len(attempts) == 1:
            raise ConnectionError("database briefly unavailable")

    bus.subscribe("bookings", "payment", flaky)
    await bus.start()

    await bus.publish("bookings", make_event(7))

    await eventually(lambda: attempts == [7, 7])


async def test_an_event_that_keeps_failing_is_dead_lettered_and_later_events_still_flow(
    make_bus: MakeBus,
) -> None:
    bus = make_bus()
    handled: list[int] = []
    dead: list[int] = []

    async def fails_on_one(event: Event) -> None:
        if event.payload["n"] == 1:
            raise ValueError("cannot process this event")
        handled.append(event.payload["n"])

    bus.subscribe("bookings", "payment", fails_on_one)
    bus.subscribe(dead_letter_topic("bookings"), "operators", recorder(dead))
    await bus.start()

    for n in range(3):
        await bus.publish("bookings", make_event(n))

    await eventually(lambda: handled == [0, 2] and dead == [1])
