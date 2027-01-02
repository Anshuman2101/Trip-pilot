"""The booking saga on its own: replies from payment and ticketing are faked by publishing them
on the bus, and the commands the saga sends are recorded."""

import asyncio
import time
from collections.abc import Callable
from uuid import uuid4

import httpx2 as httpx
import pytest

from trippilot_common.contracts import (
    BOOKING_EVENTS,
    INVENTORY_EVENTS,
    PAYMENT_COMMANDS,
    TICKETING_COMMANDS,
    Message,
    PaymentAuthorized,
    PaymentCaptured,
    PaymentDeclined,
    TicketFailed,
    TicketIssued,
    to_event,
)
from trippilot_common.events import Event

FLIGHT = "TP105-20270108"


@pytest.fixture
async def sent(booking) -> list[Event]:
    """Every command and outcome the saga publishes, in order."""
    seen: list[Event] = []

    async def record(event: Event) -> None:
        seen.append(event)

    for topic in (PAYMENT_COMMANDS, TICKETING_COMMANDS, BOOKING_EVENTS):
        booking.bus.subscribe(topic, "test-recorder", record)
    return seen


async def eventually(condition: Callable[[], bool], timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


def types(events: list[Event]) -> list[str]:
    return [event.type for event in events]


async def new_booking(client: httpx.AsyncClient, seats: list[str]) -> str:
    held = await client.post(
        "/holds",
        json={"flight_id": FLIGHT, "seats": seats},
        headers={"Idempotency-Key": uuid4().hex},
    )
    booked = await client.post(
        "/bookings",
        json={"hold_id": held.json()["hold_id"], "passenger_name": "Asha Rao"},
        headers={"Idempotency-Key": uuid4().hex},
    )
    return booked.json()["booking_id"]


async def reply(booking, message: Message) -> None:
    await booking.bus.publish(message.topic, to_event(message))


async def get(client: httpx.AsyncClient, booking_id: str) -> dict:
    return (await client.get(f"/bookings/{booking_id}")).json()


async def seat_status(client: httpx.AsyncClient, seat: str) -> str:
    seats = (await client.get(f"/flights/{FLIGHT}/seats")).json()["seats"]
    return next(s["status"] for s in seats if s["seat_no"] == seat)


async def test_happy_path_authorizes_tickets_then_captures(booking, sent: list[Event]) -> None:
    booking_id = await new_booking(booking.client, ["14A"])
    await eventually(lambda: types(sent) == ["AuthorizePayment"])
    assert sent[0].key == booking_id

    await reply(booking, PaymentAuthorized(booking_id=booking_id))
    await eventually(lambda: types(sent)[-1] == "IssueTicket")
    assert sent[-1].payload["seats"] == ["14A"]

    await reply(booking, TicketIssued(booking_id=booking_id, ticket_no="7890000000001"))
    await eventually(lambda: types(sent)[-1] == "CapturePayment")

    await reply(booking, PaymentCaptured(booking_id=booking_id))
    await eventually(lambda: types(sent)[-1] == "BookingConfirmed")

    confirmed = await get(booking.client, booking_id)
    assert (confirmed["status"], confirmed["ticket_no"]) == ("CONFIRMED", "7890000000001")
    assert await seat_status(booking.client, "14A") == "booked"


async def test_declined_payment_cancels_and_frees_the_seats(booking, sent: list[Event]) -> None:
    booking_id = await new_booking(booking.client, ["14A"])
    await eventually(lambda: types(sent) == ["AuthorizePayment"])

    await reply(booking, PaymentDeclined(booking_id=booking_id, reason="card declined"))
    await eventually(lambda: types(sent)[-1] == "BookingCancelled")

    cancelled = await get(booking.client, booking_id)
    assert (cancelled["status"], cancelled["cancel_reason"]) == ("CANCELLED", "card declined")
    assert cancelled["seats"] == ["14A"]
    assert await seat_status(booking.client, "14A") == "free"
    assert types(sent) == ["AuthorizePayment", "BookingCancelled"]


async def test_a_cancellation_announces_the_seats_free_again(booking) -> None:
    changes: list[Event] = []

    async def record(event: Event) -> None:
        changes.append(event)

    booking.bus.listen(INVENTORY_EVENTS, record)
    booking_id = await new_booking(booking.client, ["14A"])

    await reply(booking, PaymentDeclined(booking_id=booking_id, reason="card declined"))

    await eventually(lambda: [e.payload["status"] for e in changes] == ["held", "booked", "free"])
    assert changes[-1].payload["seats"] == ["14A"]
    assert changes[-1].key == FLIGHT


async def test_ticket_failure_voids_the_payment_and_frees_the_seats(
    booking, sent: list[Event]
) -> None:
    booking_id = await new_booking(booking.client, ["14A"])
    await reply(booking, PaymentAuthorized(booking_id=booking_id))
    await eventually(lambda: "IssueTicket" in types(sent))

    await reply(booking, TicketFailed(booking_id=booking_id, reason="airline rejected"))
    await eventually(lambda: types(sent)[-1] == "BookingCancelled")

    assert types(sent)[-2:] == ["VoidPayment", "BookingCancelled"]
    assert "CapturePayment" not in types(sent)
    assert (await get(booking.client, booking_id))["status"] == "CANCELLED"
    assert await seat_status(booking.client, "14A") == "free"


async def test_a_duplicated_reply_is_ignored(booking, sent: list[Event]) -> None:
    booking_id = await new_booking(booking.client, ["14A"])

    for _ in range(3):
        await reply(booking, PaymentAuthorized(booking_id=booking_id))
    await eventually(lambda: "IssueTicket" in types(sent))
    await asyncio.sleep(0.2)  # time for any extra command to show up

    assert types(sent).count("IssueTicket") == 1
    assert (await get(booking.client, booking_id))["status"] == "PAYMENT_AUTHORIZED"


async def test_a_reply_out_of_order_is_ignored(booking, sent: list[Event]) -> None:
    booking_id = await new_booking(booking.client, ["14A"])

    await reply(booking, TicketIssued(booking_id=booking_id, ticket_no="7890000000001"))
    await asyncio.sleep(0.2)

    booking_now = await get(booking.client, booking_id)
    assert (booking_now["status"], booking_now["ticket_no"]) == ("PENDING", None)
    assert types(sent) == ["AuthorizePayment"]
