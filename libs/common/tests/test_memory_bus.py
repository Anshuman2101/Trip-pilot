import asyncio

import pytest

from trippilot_common.adapters.memory_bus import InMemoryEventBus
from trippilot_common.events import Event, Handler


def make_event(n: int) -> Event:
    return Event(type="TestEvent", key="booking-1", payload={"n": n})


def recorder(into: list[int]) -> Handler:
    async def handle(event: Event) -> None:
        into.append(event.payload["n"])

    return handle


async def settle(bus: InMemoryEventBus) -> None:
    await asyncio.wait_for(bus.wait_until_idle(), timeout=2)


@pytest.fixture
async def bus():
    bus = InMemoryEventBus()
    yield bus
    await bus.stop()


async def test_every_consumer_group_receives_every_event(bus: InMemoryEventBus) -> None:
    payments: list[int] = []
    notifications: list[int] = []
    bus.subscribe("bookings", "payment", recorder(payments))
    bus.subscribe("bookings", "notifications", recorder(notifications))
    await bus.start()

    await bus.publish("bookings", make_event(1))
    await settle(bus)

    assert payments == [1]
    assert notifications == [1]


async def test_events_are_handled_in_publish_order(bus: InMemoryEventBus) -> None:
    seen: list[int] = []
    bus.subscribe("bookings", "payment", recorder(seen))
    await bus.start()

    for n in range(50):
        await bus.publish("bookings", make_event(n))
    await settle(bus)

    assert seen == list(range(50))


async def test_failing_handler_does_not_block_later_events(bus: InMemoryEventBus) -> None:
    seen: list[int] = []

    async def flaky(event: Event) -> None:
        if event.payload["n"] == 1:
            raise RuntimeError("boom")
        seen.append(event.payload["n"])

    bus.subscribe("bookings", "payment", flaky)
    await bus.start()

    for n in range(3):
        await bus.publish("bookings", make_event(n))
    await settle(bus)

    assert seen == [0, 2]


async def test_idle_waits_for_events_published_by_handlers(bus: InMemoryEventBus) -> None:
    tickets: list[int] = []

    async def pay(event: Event) -> None:
        await bus.publish("payments", make_event(event.payload["n"] * 10))

    bus.subscribe("bookings", "payment", pay)
    bus.subscribe("payments", "ticketing", recorder(tickets))
    await bus.start()

    await bus.publish("bookings", make_event(1))
    await settle(bus)

    assert tickets == [10]


async def test_subscribing_after_start_receives_new_events(bus: InMemoryEventBus) -> None:
    seen: list[int] = []
    await bus.start()
    bus.subscribe("bookings", "payment", recorder(seen))

    await bus.publish("bookings", make_event(1))
    await settle(bus)

    assert seen == [1]


async def test_events_without_subscribers_are_dropped(bus: InMemoryEventBus) -> None:
    await bus.start()

    await bus.publish("nobody-listens", make_event(1))

    await settle(bus)


def test_same_group_cannot_subscribe_twice() -> None:
    bus = InMemoryEventBus()
    bus.subscribe("bookings", "payment", recorder([]))

    with pytest.raises(ValueError, match="already subscribed"):
        bus.subscribe("bookings", "payment", recorder([]))
