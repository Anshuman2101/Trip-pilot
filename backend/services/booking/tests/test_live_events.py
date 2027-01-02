"""Seat changes announced for live seat maps, and the seat map's hold end times."""

import asyncio
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import uuid4

import httpx2 as httpx

from trippilot_common.contracts import INVENTORY_EVENTS, SeatsChanged, parse
from trippilot_common.events import Event

FLIGHT = "TP105-20270108"  # BLR -> GOI on the schedule day


async def hold(client: httpx.AsyncClient, seats: list[str], key: str | None = None) -> dict:
    response = await client.post(
        "/holds",
        json={"flight_id": FLIGHT, "seats": seats},
        headers={"Idempotency-Key": key or uuid4().hex},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def eventually(condition: Callable[[], bool], timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        await asyncio.sleep(0.02)


async def test_holds_releases_and_bookings_are_announced(booking) -> None:
    changes: list[SeatsChanged] = []

    async def record(event: Event) -> None:
        changes.append(parse(event))

    booking.bus.listen(INVENTORY_EVENTS, record)
    client = booking.client

    first = await hold(client, ["14A", "14B"])
    await eventually(lambda: len(changes) == 1)
    await client.delete(f"/holds/{first['hold_id']}")
    await eventually(lambda: len(changes) == 2)
    second = await hold(client, ["14A"], key="retry-me")
    await hold(client, ["14A"], key="retry-me")  # a retry: nothing new to announce
    await eventually(lambda: len(changes) == 3)
    booked = await client.post(
        "/bookings",
        json={"hold_id": second["hold_id"], "passenger_name": "Asha Rao"},
        headers={"Idempotency-Key": uuid4().hex},
    )
    assert booked.status_code == 201
    await eventually(lambda: len(changes) == 4)  # sent by the outbox relay

    assert [(c.seats, c.status) for c in changes] == [
        (["14A", "14B"], "held"),
        (["14A", "14B"], "free"),
        (["14A"], "held"),
        (["14A"], "booked"),
    ]
    assert changes[0].expires_at == datetime.fromisoformat(first["expires_at"])
    assert {c.flight_id for c in changes} == {FLIGHT}


async def test_the_seat_map_says_when_each_hold_ends(client: httpx.AsyncClient) -> None:
    held = await hold(client, ["14A"])

    seats = {
        s["seat_no"]: s for s in (await client.get(f"/flights/{FLIGHT}/seats")).json()["seats"]
    }

    until = datetime.fromisoformat(seats["14A"]["held_until"])
    assert seats["14A"]["status"] == "held"
    assert abs(until - datetime.fromisoformat(held["expires_at"])) < timedelta(seconds=2)
    assert seats["14B"]["held_until"] is None
